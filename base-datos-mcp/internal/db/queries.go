package db

import (
	"context"
	"database/sql/driver"
	"encoding/base64"
	"errors"
	"fmt"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgtype"

	"github.com/Sebastian-G-0607/IA1-Proyecto2-GRUPO14_VACDIC2026/base-datos-mcp/internal/config"
	"github.com/Sebastian-G-0607/IA1-Proyecto2-GRUPO14_VACDIC2026/base-datos-mcp/internal/sqlguard"
)

// Relacion describe una tabla o vista visible para el rol.
type Relacion struct {
	Nombre      string `json:"nombre"`
	Tipo        string `json:"tipo"`
	Descripcion string `json:"descripcion"`
}

// Columna describe una columna de una tabla o vista.
type Columna struct {
	Columna     string `json:"columna"`
	Tipo        string `json:"tipo"`
	Descripcion string `json:"descripcion"`
}

// DefinicionVista contiene la definición de una tabla/vista visible.
type DefinicionVista struct {
	Nombre          string    `json:"nombre"`
	Tipo            string    `json:"tipo"`
	Descripcion     string    `json:"descripcion"`
	Columnas        []Columna `json:"columnas"`
	EjemploConsulta string    `json:"ejemplo_consulta"`
}

// ResultadoConsulta es el resultado tabular de una consulta SELECT.
type ResultadoConsulta struct {
	Columnas       []string `json:"columnas"`
	Filas          [][]any  `json:"filas"`
	NumFilas       int      `json:"num_filas"`
	Truncado       bool     `json:"truncado"`
	LimiteAplicado int      `json:"limite_aplicado"`
	SQL            string   `json:"sql_ejecutado"`
}

// ResultadoExplain contiene el plan de ejecución sin ANALYZE.
type ResultadoExplain struct {
	SQL  string `json:"sql"`
	Plan string `json:"plan"`
}

const consultaRelaciones = `
SELECT
  c.relname,
  CASE c.relkind
    WHEN 'r' THEN 'tabla'
    WHEN 'p' THEN 'tabla particionada'
    WHEN 'v' THEN 'vista'
    WHEN 'm' THEN 'vista materializada'
    ELSE c.relkind::text
  END,
  COALESCE(obj_description(c.oid, 'pg_class'), '')
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = $1
  AND c.relkind IN ('r', 'p', 'v', 'm')
  AND has_table_privilege(current_user, c.oid, 'SELECT')
ORDER BY c.relname`

// ListarRelaciones devuelve las tablas y vistas sobre las que el usuario de BD
// del rol tiene SELECT.
func (m *Manager) ListarRelaciones(ctx context.Context, role string) ([]Relacion, error) {
	pool, err := m.Pool(role)
	if err != nil {
		return nil, err
	}
	queryCtx, cancel := context.WithTimeout(ctx, m.cfg.QueryTimeout)
	defer cancel()
	rows, err := pool.Query(queryCtx, consultaRelaciones, m.cfg.Schema)
	if err != nil {
		return nil, m.errorBD(err)
	}
	defer rows.Close()

	relaciones := make([]Relacion, 0)
	for rows.Next() {
		var r Relacion
		if err := rows.Scan(&r.Nombre, &r.Tipo, &r.Descripcion); err != nil {
			return nil, m.errorBD(err)
		}
		relaciones = append(relaciones, r)
	}
	if err := rows.Err(); err != nil {
		return nil, m.errorBD(err)
	}
	return relaciones, nil
}

// DescribirRelacion devuelve columnas, tipos y ejemplo de consulta de una
// tabla/vista visible. Si no existe o el rol no puede leerla devuelve
// ErrRelacionNoVisible.
func (m *Manager) DescribirRelacion(ctx context.Context, role, nombre string) (DefinicionVista, error) {
	nombre = normalizarNombreRelacion(nombre)
	if !esIdentificadorSimple(nombre) {
		return DefinicionVista{}, errors.New("nombre de vista inválido: use solo letras, números y guion bajo")
	}
	pool, err := m.Pool(role)
	if err != nil {
		return DefinicionVista{}, err
	}
	queryCtx, cancel := context.WithTimeout(ctx, m.cfg.QueryTimeout)
	defer cancel()

	var (
		oid         uint32
		relkind     string
		descripcion string
	)
	err = pool.QueryRow(queryCtx, `
SELECT c.oid, c.relkind::text, COALESCE(obj_description(c.oid, 'pg_class'), '')
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = $2
  AND c.relname = $1
  AND c.relkind IN ('r', 'p', 'v', 'm')
  AND has_table_privilege(current_user, c.oid, 'SELECT')`, nombre, m.cfg.Schema).
		Scan(&oid, &relkind, &descripcion)
	if errors.Is(err, pgx.ErrNoRows) {
		return DefinicionVista{}, ErrRelacionNoVisible
	}
	if err != nil {
		return DefinicionVista{}, m.errorBD(err)
	}

	rows, err := pool.Query(queryCtx, `
SELECT
  a.attname,
  format_type(a.atttypid, a.atttypmod),
  COALESCE(col_description($1::oid, a.attnum), '')
FROM pg_attribute a
WHERE a.attrelid = $1::oid
  AND a.attnum > 0
  AND NOT a.attisdropped
ORDER BY a.attnum`, oid)
	if err != nil {
		return DefinicionVista{}, m.errorBD(err)
	}
	defer rows.Close()

	columnas := make([]Columna, 0)
	for rows.Next() {
		var c Columna
		if err := rows.Scan(&c.Columna, &c.Tipo, &c.Descripcion); err != nil {
			return DefinicionVista{}, m.errorBD(err)
		}
		columnas = append(columnas, c)
	}
	if err := rows.Err(); err != nil {
		return DefinicionVista{}, m.errorBD(err)
	}

	ident := pgx.Identifier{nombre}.Sanitize()
	return DefinicionVista{
		Nombre:          nombre,
		Tipo:            tipoRelacion(relkind),
		Descripcion:     descripcion,
		Columnas:        columnas,
		EjemploConsulta: fmt.Sprintf("SELECT * FROM %s.%s LIMIT 10", pgx.Identifier{m.cfg.Schema}.Sanitize(), ident),
	}, nil
}

// Consultar valida y ejecuta una única sentencia SELECT en una transacción de
// solo lectura, con límite de filas y tiempo máximo. El usuario de BD lo
// determina el pool del rol del token.
func (m *Manager) Consultar(ctx context.Context, role, userSQL string, limite int) (ResultadoConsulta, error) {
	pool, err := m.Pool(role)
	if err != nil {
		return ResultadoConsulta{}, err
	}
	validado, err := sqlguard.ValidateSelect(userSQL, m.cfg.MaxSQLLength)
	if err != nil {
		return ResultadoConsulta{}, err
	}
	if limite <= 0 {
		limite = m.cfg.DefaultLimit
	}
	if limite > m.cfg.MaxRows {
		limite = m.cfg.MaxRows
	}

	queryCtx, cancel := context.WithTimeout(ctx, m.cfg.QueryTimeout)
	defer cancel()
	tx, err := pool.BeginTx(queryCtx, pgx.TxOptions{AccessMode: pgx.ReadOnly})
	if err != nil {
		return ResultadoConsulta{}, m.errorBD(err)
	}
	defer func() { _ = tx.Rollback(context.Background()) }()
	if err := m.prepararTransaccion(queryCtx, tx); err != nil {
		return ResultadoConsulta{}, err
	}

	// El envoltorio:
	//   1) mantiene una única sentencia SELECT,
	//   2) garantiza el límite de filas en PostgreSQL, y
	//   3) pide una fila extra para saber si el resultado fue truncado.
	sqlEnvuelto := fmt.Sprintf(
		"SELECT * FROM (\n%s\n) AS robotin_consulta\nLIMIT %d",
		validado, limite+1,
	)
	rows, err := tx.Query(queryCtx, sqlEnvuelto)
	if err != nil {
		return ResultadoConsulta{}, m.errorBD(err)
	}
	defer rows.Close()

	fields := rows.FieldDescriptions()
	columnas := make([]string, 0, len(fields))
	oids := make([]uint32, 0, len(fields))
	for _, fd := range fields {
		columnas = append(columnas, string(fd.Name))
		oids = append(oids, fd.DataTypeOID)
	}

	filas := make([][]any, 0)
	truncado := false
	for rows.Next() {
		if len(filas) >= limite {
			truncado = true
			break
		}
		vals, err := rows.Values()
		if err != nil {
			return ResultadoConsulta{}, m.errorBD(err)
		}
		fila := make([]any, len(vals))
		for i, v := range vals {
			fila[i] = normalizarValor(v, oids[i])
		}
		filas = append(filas, fila)
	}
	if err := rows.Err(); err != nil {
		return ResultadoConsulta{}, m.errorBD(err)
	}

	return ResultadoConsulta{
		Columnas:       columnas,
		Filas:          filas,
		NumFilas:       len(filas),
		Truncado:       truncado,
		LimiteAplicado: limite,
		SQL:            validado,
	}, nil
}

// Explicar devuelve el plan de ejecución (EXPLAIN sin ANALYZE). Solo el rol
// gerente puede invocarlo.
func (m *Manager) Explicar(ctx context.Context, role, userSQL string) (ResultadoExplain, error) {
	if role != config.RolGerente {
		return ResultadoExplain{}, errors.New("solo el rol gerente puede explicar consultas")
	}
	pool, err := m.Pool(role)
	if err != nil {
		return ResultadoExplain{}, err
	}
	validado, err := sqlguard.ValidateSelect(userSQL, m.cfg.MaxSQLLength)
	if err != nil {
		return ResultadoExplain{}, err
	}

	queryCtx, cancel := context.WithTimeout(ctx, m.cfg.QueryTimeout)
	defer cancel()
	tx, err := pool.BeginTx(queryCtx, pgx.TxOptions{AccessMode: pgx.ReadOnly})
	if err != nil {
		return ResultadoExplain{}, m.errorBD(err)
	}
	defer func() { _ = tx.Rollback(context.Background()) }()
	if err := m.prepararTransaccion(queryCtx, tx); err != nil {
		return ResultadoExplain{}, err
	}

	rows, err := tx.Query(queryCtx, "EXPLAIN (FORMAT TEXT)\n"+validado)
	if err != nil {
		return ResultadoExplain{}, m.errorBD(err)
	}
	defer rows.Close()

	lineas := make([]string, 0)
	for rows.Next() {
		vals, err := rows.Values()
		if err != nil {
			return ResultadoExplain{}, m.errorBD(err)
		}
		if len(vals) > 0 {
			lineas = append(lineas, textoDeValor(vals[0]))
		}
	}
	if err := rows.Err(); err != nil {
		return ResultadoExplain{}, m.errorBD(err)
	}
	return ResultadoExplain{SQL: validado, Plan: strings.Join(lineas, "\n")}, nil
}

func (m *Manager) prepararTransaccion(ctx context.Context, tx pgx.Tx) error {
	if _, err := tx.Exec(ctx, fmt.Sprintf("SET LOCAL statement_timeout = %d", m.cfg.QueryTimeout.Milliseconds())); err != nil {
		return m.errorBD(err)
	}
	if _, err := tx.Exec(ctx, "SET LOCAL search_path = "+pgx.Identifier{m.cfg.Schema}.Sanitize()); err != nil {
		return m.errorBD(err)
	}
	return nil
}

func (m *Manager) errorBD(err error) error {
	if err == nil {
		return nil
	}
	if errors.Is(err, context.DeadlineExceeded) {
		return fmt.Errorf("la consulta excedió el tiempo máximo permitido (%s)", m.cfg.QueryTimeout)
	}
	if errors.Is(err, context.Canceled) {
		return errors.New("la operación fue cancelada")
	}
	var connErr *pgconn.ConnectError
	if errors.As(err, &connErr) {
		return errors.New("no se pudo conectar con la base de datos de la farmacia")
	}
	var pgErr *pgconn.PgError
	if errors.As(err, &pgErr) {
		switch pgErr.Code {
		case "57014":
			return fmt.Errorf("la consulta excedió el tiempo máximo permitido (%s)", m.cfg.QueryTimeout)
		case "25006":
			return errors.New("operación no permitida: la transacción es de solo lectura")
		case "42501":
			return errors.New("permiso denegado: el rol no tiene privilegios para leer ese objeto")
		case "42P01":
			return errors.New("la tabla o vista no existe o no está disponible para el rol")
		case "42703":
			return fmt.Errorf("la columna no existe: %s", pgErr.Message)
		case "42601":
			return fmt.Errorf("error de sintaxis SQL: %s", pgErr.Message)
		case "53300":
			return errors.New("la base de datos alcanzó el límite de conexiones")
		case "08000", "08001", "08003", "08004", "08006", "08007", "08P01":
			return errors.New("no se pudo conectar con la base de datos de la farmacia")
		default:
			return fmt.Errorf("error de PostgreSQL: %s", pgErr.Message)
		}
	}
	return errors.New("no se pudo ejecutar la operación en la base de datos de la farmacia")
}

func normalizarNombreRelacion(nombre string) string {
	nombre = strings.TrimSpace(nombre)
	nombre = strings.TrimPrefix(nombre, "public.")
	return nombre
}

func esIdentificadorSimple(nombre string) bool {
	if nombre == "" {
		return false
	}
	for i := 0; i < len(nombre); i++ {
		c := nombre[i]
		if (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || c == '_' {
			continue
		}
		if i > 0 && ((c >= '0' && c <= '9') || c == '$') {
			continue
		}
		return false
	}
	return true
}

func tipoRelacion(relkind string) string {
	switch relkind {
	case "r":
		return "tabla"
	case "p":
		return "tabla particionada"
	case "v":
		return "vista"
	case "m":
		return "vista materializada"
	default:
		return relkind
	}
}

func normalizarValor(v any, oid uint32) any {
	if v == nil {
		return nil
	}
	switch x := v.(type) {
	case pgtype.UUID:
		if !x.Valid {
			return nil
		}
		return formatearUUID(x.Bytes)
	case *pgtype.UUID:
		if x == nil || !x.Valid {
			return nil
		}
		return formatearUUID(x.Bytes)
	case pgtype.Numeric:
		if !x.Valid {
			return nil
		}
		return x
	case *pgtype.Numeric:
		if x == nil || !x.Valid {
			return nil
		}
		return *x
	case pgtype.Time:
		if !x.Valid {
			return nil
		}
		return valorDeValuer(x)
	case *pgtype.Time:
		if x == nil || !x.Valid {
			return nil
		}
		return valorDeValuer(x)
	case pgtype.Interval:
		if !x.Valid {
			return nil
		}
		return valorDeValuer(x)
	case *pgtype.Interval:
		if x == nil || !x.Valid {
			return nil
		}
		return valorDeValuer(x)
	case time.Time:
		if oid == pgtype.DateOID {
			return x.Format("2006-01-02")
		}
		return x.Format(time.RFC3339Nano)
	case []byte:
		switch oid {
		case pgtype.ByteaOID:
			return base64.StdEncoding.EncodeToString(x)
		default:
			return string(x)
		}
	case [16]byte:
		if oid == pgtype.UUIDOID {
			return formatearUUID(x)
		}
		return x
	default:
		return x
	}
}

func valorDeValuer(v driver.Valuer) any {
	if val, err := v.Value(); err == nil {
		return val
	}
	return fmt.Sprint(v)
}

func formatearUUID(b [16]byte) string {
	return fmt.Sprintf(
		"%x-%x-%x-%x-%x",
		b[0:4], b[4:6], b[6:8], b[8:10], b[10:16],
	)
}

func textoDeValor(v any) string {
	switch x := v.(type) {
	case nil:
		return ""
	case string:
		return x
	case []byte:
		return string(x)
	case time.Time:
		return x.Format(time.RFC3339Nano)
	default:
		return fmt.Sprint(x)
	}
}