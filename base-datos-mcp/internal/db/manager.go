package db

import (
	"context"
	"errors"
	"fmt"
	"net"
	"net/url"
	"strconv"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/Sebastian-G-0607/IA1-Proyecto2-GRUPO14_VACDIC2026/base-datos-mcp/internal/config"
)

var ErrRelacionNoVisible = errors.New("la tabla o vista no existe o el rol no tiene permiso para leerla")

// Manager administra los pools de conexión por rol.
type Manager struct {
	cfg   config.DBConfig
	pools map[string]*pgxpool.Pool
}

// NewManager crea un pool por cada rol (cliente, farmacéutico y gerente).
func NewManager(ctx context.Context, cfg config.DBConfig) (*Manager, error) {
	if cfg.MaxRows <= 0 {
		return nil, errors.New("DB_MAX_ROWS debe ser mayor que cero")
	}
	if cfg.QueryTimeout <= 0 {
		return nil, errors.New("DB_QUERY_TIMEOUT_SECONDS debe ser mayor que cero")
	}
	if strings.TrimSpace(cfg.Schema) == "" {
		cfg.Schema = "farmacia"
	}
	esquema := pgx.Identifier{cfg.Schema}.Sanitize()
	m := &Manager{cfg: cfg, pools: make(map[string]*pgxpool.Pool, len(config.RolesDevueltos))}
	for _, role := range config.RolesDevueltos {
		rc, ok := cfg.RoleDBConfigFor(role)
		if !ok {
			m.Close()
			return nil, fmt.Errorf("falta configuración de base de datos para el rol %s", role)
		}
		dsn, err := construirDSN(cfg, rc, role)
		if err != nil {
			m.Close()
			return nil, err
		}
		poolCfg, err := pgxpool.ParseConfig(dsn)
		if err != nil {
			m.Close()
			return nil, fmt.Errorf(
				"configuración de conexión inválida para el rol %s; revise DB_HOST, DB_PORT, DB_NAME y DB_SSLMODE",
				role,
			)
		}
		if cfg.MaxConns > 0 {
			poolCfg.MaxConns = cfg.MaxConns
		}
		if cfg.ConnectTimeout > 0 {
			poolCfg.ConnConfig.ConnectTimeout = cfg.ConnectTimeout
		}
		poolCfg.MaxConnLifetime = 30 * time.Minute
		poolCfg.MaxConnIdleTime = 5 * time.Minute
		poolCfg.HealthCheckPeriod = time.Minute

		timeoutMS := cfg.QueryTimeout.Milliseconds()
		poolCfg.AfterConnect = func(ctx context.Context, conn *pgx.Conn) error {
			// Aunque existiera un error de programación, la sesión no podrá
			// escribir en tablas persistentes.
			if _, err := conn.Exec(ctx, "SET default_transaction_read_only = on"); err != nil {
				return err
			}
			if _, err := conn.Exec(ctx, fmt.Sprintf("SET statement_timeout = %d", timeoutMS)); err != nil {
				return err
			}
			_, err := conn.Exec(ctx, "SET search_path = "+esquema)
			return err
		}

		pool, err := pgxpool.NewWithConfig(ctx, poolCfg)
		if err != nil {
			m.Close()
			return nil, fmt.Errorf("no se pudo crear el pool de base de datos del rol %s", role)
		}
		m.pools[role] = pool
	}
	return m, nil
}

// Close cierra todos los pools.
func (m *Manager) Close() {
	for _, pool := range m.pools {
		if pool != nil {
			pool.Close()
		}
	}
}

// Pool devuelve el pool correspondiente a un rol validado del JWT.
func (m *Manager) Pool(role string) (*pgxpool.Pool, error) {
	pool, ok := m.pools[role]
	if !ok || pool == nil {
		return nil, fmt.Errorf("el rol no está autorizado para esta operación")
	}
	return pool, nil
}

// Salud comprueba la conectividad de cada pool. Devuelve el estado por rol.
func (m *Manager) Salud(ctx context.Context) map[string]bool {
	out := make(map[string]bool, len(m.pools))
	for _, role := range config.RolesDevueltos {
		pool := m.pools[role]
		if pool == nil {
			out[role] = false
			continue
		}
		pingCtx, cancel := context.WithTimeout(ctx, 2*time.Second)
		err := pool.Ping(pingCtx)
		cancel()
		out[role] = err == nil
	}
	return out
}

func construirDSN(cfg config.DBConfig, rc config.RoleDBConfig, role string) (string, error) {
	if strings.TrimSpace(rc.DSN) != "" {
		return strings.TrimSpace(rc.DSN), nil
	}
	if strings.TrimSpace(rc.User) == "" {
		return "", fmt.Errorf("falta el usuario de base de datos para el rol %s", role)
	}
	if rc.Password == "" {
		return "", fmt.Errorf("falta la contraseña de base de datos para el rol %s", role)
	}
	if strings.TrimSpace(cfg.Database) == "" {
		return "", errors.New("DB_NAME no puede estar vacío")
	}
	u := &url.URL{
		Scheme: "postgres",
		User:   url.UserPassword(rc.User, rc.Password),
		Host:   net.JoinHostPort(cfg.Host, strconv.Itoa(cfg.Port)),
		Path:   "/" + cfg.Database,
	}
	q := u.Query()
	if strings.TrimSpace(cfg.SSLMode) != "" {
		q.Set("sslmode", strings.TrimSpace(cfg.SSLMode))
	}
	q.Set("application_name", "base-datos-mcp-"+role)
	u.RawQuery = q.Encode()
	return u.String(), nil
}