package mcpserver_test

import (
	"context"
	"crypto/rand"
	"crypto/rsa"
	"crypto/x509"
	"encoding/hex"
	"encoding/json"
	"encoding/pem"
	"fmt"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/golang-jwt/jwt/v5"
	"github.com/jackc/pgx/v5"
	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/Sebastian-G-0607/IA1-Proyecto2-GRUPO14_VACDIC2026/base-datos-mcp/internal/auth"
	"github.com/Sebastian-G-0607/IA1-Proyecto2-GRUPO14_VACDIC2026/base-datos-mcp/internal/config"
	"github.com/Sebastian-G-0607/IA1-Proyecto2-GRUPO14_VACDIC2026/base-datos-mcp/internal/db"
	"github.com/Sebastian-G-0607/IA1-Proyecto2-GRUPO14_VACDIC2026/base-datos-mcp/internal/mcpserver"
)

const emisorPrueba = "robotin-mcp-client"

type entornoPrueba struct {
	endpoint  string
	ts        *httptest.Server
	priv      *rsa.PrivateKey
	manager   *db.Manager
	dbName    string
	baseURL   *url.URL
	passwords map[string]string
}

// TestIntegracionBaseDatosMCP requiere una instancia desechable de PostgreSQL:
//
//	TEST_POSTGRES_ADMIN_DSN='postgres://postgres:postgres@localhost:55432/postgres?sslmode=disable' go test ./...
//
// El test crea una base temporal, ejecuta schema/data/roles.sql, levanta el
// servidor MCP en httptest y lo prueba con el cliente MCP oficial.
func TestIntegracionBaseDatosMCP(t *testing.T) {
	adminDSN := strings.TrimSpace(os.Getenv("TEST_POSTGRES_ADMIN_DSN"))
	if adminDSN == "" {
		t.Skip("defina TEST_POSTGRES_ADMIN_DSN para ejecutar las pruebas de integración")
	}
	env := prepararEntorno(t, adminDSN)

	t.Run("autenticacion y origin", func(t *testing.T) {
		probarAutenticacionHTTP(t, env)
	})
	t.Run("descubrimiento y tools por rol", func(t *testing.T) {
		probarDescubrimientoYHerramientas(t, env)
	})
	t.Run("permisos directos en PostgreSQL", func(t *testing.T) {
		probarPermisosPostgreSQL(t, env)
	})
	t.Run("recursos y prompt", func(t *testing.T) {
		probarRecursosYPrompt(t, env)
	})
	t.Run("limites y tiempo maximo", func(t *testing.T) {
		probarLimitesYTiempo(t, env)
	})
	t.Run("reutilizar Mcp-Session-Id con otro token no filtra identidad", func(t *testing.T) {
		probarReusoSesionConOtroToken(t, env)
	})
}

func prepararEntorno(t *testing.T, adminDSN string) *entornoPrueba {
	t.Helper()
	ctx := context.Background()
	baseURL, err := url.Parse(adminDSN)
	if err != nil || (baseURL.Scheme != "postgres" && baseURL.Scheme != "postgresql") {
		t.Fatalf("TEST_POSTGRES_ADMIN_DSN debe ser una URL postgres://...: %v", err)
	}
	adminMain, err := pgx.Connect(ctx, adminDSN)
	if err != nil {
		t.Fatalf("conectar como administrador: %v", err)
	}
	dbName := fmt.Sprintf("robotin_test_%d", time.Now().UnixNano())
	if _, err := adminMain.Exec(ctx, "CREATE DATABASE "+pgx.Identifier{dbName}.Sanitize()); err != nil {
		_ = adminMain.Close(ctx)
		t.Fatalf("crear base temporal: %v", err)
	}
	_ = adminMain.Close(ctx)

	t.Cleanup(func() {
		c, err := pgx.Connect(context.Background(), adminDSN)
		if err != nil {
			t.Logf("no se pudo conectar para eliminar %s: %v", dbName, err)
			return
		}
		defer c.Close(context.Background())
		if _, err := c.Exec(context.Background(),
			"DROP DATABASE "+pgx.Identifier{dbName}.Sanitize()+" WITH (FORCE)"); err != nil {
			t.Logf("no se pudo eliminar la base temporal %s: %v", dbName, err)
		}
	})

	adminURL := *baseURL
	adminURL.Path = "/" + dbName
	adminTest, err := pgx.Connect(ctx, adminURL.String())
	if err != nil {
		t.Fatalf("conectar a la base temporal: %v", err)
	}
	t.Cleanup(func() { _ = adminTest.Close(context.Background()) })

	ejecutarSQLArchivo(t, ctx, adminTest, filepath.Join("..", "..", "tests", "schema_prueba.sql"))
	ejecutarSQLArchivo(t, ctx, adminTest, filepath.Join("..", "..", "tests", "datos_prueba.sql"))
	ejecutarSQLArchivo(t, ctx, adminTest, filepath.Join("..", "..", "roles.sql"))
	// roles.sql debe poder aplicarse más de una vez sin errores.
	ejecutarSQLArchivo(t, ctx, adminTest, filepath.Join("..", "..", "roles.sql"))

	passwords := map[string]string{
		"robotin_auth":         passwordAleatorio(t),
		"robotin_cliente":      passwordAleatorio(t),
		"robotin_farmaceutico": passwordAleatorio(t),
		"robotin_gerente":      passwordAleatorio(t),
	}
	for rol, pass := range passwords {
		if _, err := adminTest.Exec(ctx,
			fmt.Sprintf("ALTER ROLE %s WITH PASSWORD '%s'", pgx.Identifier{rol}.Sanitize(), pass)); err != nil {
			t.Fatalf("asignar contraseña a %s: %v", rol, err)
		}
	}

	sslmode := baseURL.Query().Get("sslmode")
	if sslmode == "" {
		sslmode = "prefer"
	}
	port := 5432
	if p := baseURL.Port(); p != "" {
		port, err = strconv.Atoi(p)
		if err != nil {
			t.Fatalf("puerto inválido en TEST_POSTGRES_ADMIN_DSN: %v", err)
		}
	}
	dbCfg := config.DBConfig{
		Host:           baseURL.Hostname(),
		Port:           port,
		Database:       dbName,
		Schema:         "farmacia",
		SSLMode:        sslmode,
		MaxConns:       4,
		ConnectTimeout: 5 * time.Second,
		QueryTimeout:   2 * time.Second,
		MaxRows:        500,
		DefaultLimit:   100,
		MaxSQLLength:   20000,
		Roles: map[string]config.RoleDBConfig{
			config.RolCliente:      {User: "robotin_cliente", Password: passwords["robotin_cliente"]},
			config.RolFarmaceutico: {User: "robotin_farmaceutico", Password: passwords["robotin_farmaceutico"]},
			config.RolGerente:      {User: "robotin_gerente", Password: passwords["robotin_gerente"]},
		},
	}
	manager, err := db.NewManager(ctx, dbCfg)
	if err != nil {
		t.Fatalf("NewManager: %v", err)
	}
	t.Cleanup(manager.Close)

	priv, pub := generarClaves(t)
	verifier, err := auth.NewVerifier(
		pub,
		[]string{emisorPrueba},
		"",
		30*time.Second,
		nil,
		"/health",
	)
	if err != nil {
		t.Fatalf("NewVerifier: %v", err)
	}

	servidorBase := mcpserver.NuevoServidor(manager, false)
	servidorGerente := mcpserver.NuevoServidor(manager, true)
	mcpHandler := mcp.NewStreamableHTTPHandler(func(r *http.Request) *mcp.Server {
		claims, ok := auth.ClaimsDesdeContexto(r.Context())
		if ok && claims.Role == config.RolGerente {
			return servidorGerente
		}
		return servidorBase
	}, &mcp.StreamableHTTPOptions{
		JSONResponse: true,
		Stateless:    true,
	})

	mux := http.NewServeMux()
	mux.Handle("/mcp", mcpHandler)
	ts := httptest.NewServer(verifier.Middleware(mux))
	t.Cleanup(ts.Close)

	return &entornoPrueba{
		endpoint:  ts.URL + "/mcp",
		ts:        ts,
		priv:      priv,
		manager:   manager,
		dbName:    dbName,
		baseURL:   baseURL,
		passwords: passwords,
	}
}

func ejecutarSQLArchivo(t *testing.T, ctx context.Context, conn *pgx.Conn, ruta string) {
	t.Helper()
	data, err := os.ReadFile(ruta)
	if err != nil {
		t.Fatalf("leer %s: %v", ruta, err)
	}
	if _, err := conn.PgConn().Exec(ctx, string(data)).ReadAll(); err != nil {
		t.Fatalf("ejecutar %s: %v", ruta, err)
	}
}

func passwordAleatorio(t *testing.T) string {
	t.Helper()
	b := make([]byte, 16)
	if _, err := rand.Read(b); err != nil {
		t.Fatalf("generar contraseña aleatoria: %v", err)
	}
	return hex.EncodeToString(b)
}

func generarClaves(t *testing.T) (*rsa.PrivateKey, []byte) {
	t.Helper()
	priv, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		t.Fatalf("generar clave RSA: %v", err)
	}
	der, err := x509.MarshalPKIXPublicKey(&priv.PublicKey)
	if err != nil {
		t.Fatalf("serializar clave pública: %v", err)
	}
	return priv, pem.EncodeToMemory(&pem.Block{Type: "PUBLIC KEY", Bytes: der})
}

func firmarToken(t *testing.T, priv *rsa.PrivateKey, role, sub string, expDelta time.Duration) string {
	t.Helper()
	now := time.Now().UTC()
	claims := jwt.MapClaims{
		"sub":      sub,
		"username": "usuario-" + sub,
		"role":     role,
		"iss":      emisorPrueba,
		"iat":      now.Unix(),
		"nbf":      now.Unix(),
		"exp":      now.Add(expDelta).Unix(),
		"jti":      fmt.Sprintf("jti-%d", now.UnixNano()),
	}
	switch role {
	case config.RolCliente:
		claims["cliente_id"] = 1
		claims["sucursal_id"] = nil
	case config.RolFarmaceutico:
		claims["cliente_id"] = nil
		claims["sucursal_id"] = 1
	default:
		claims["cliente_id"] = nil
		claims["sucursal_id"] = nil
	}
	token := jwt.NewWithClaims(jwt.SigningMethodRS256, claims)
	signed, err := token.SignedString(priv)
	if err != nil {
		t.Fatalf("firmar JWT: %v", err)
	}
	return signed
}

type bearerRoundTripper struct {
	token string
	base  http.RoundTripper
}

func (b bearerRoundTripper) RoundTrip(req *http.Request) (*http.Response, error) {
	cloned := req.Clone(req.Context())
	cloned.Header.Set("Authorization", "Bearer "+b.token)
	base := b.base
	if base == nil {
		base = http.DefaultTransport
	}
	return base.RoundTrip(cloned)
}

func (e *entornoPrueba) sesion(t *testing.T, role string) *mcp.ClientSession {
	t.Helper()
	token := firmarToken(t, e.priv, role, "usuario-prueba", 10*time.Minute)
	client := mcp.NewClient(&mcp.Implementation{Name: "test-client", Version: "0.1.0"}, nil)
	transport := &mcp.StreamableClientTransport{
		Endpoint:   e.endpoint,
		HTTPClient: &http.Client{Transport: bearerRoundTripper{token: token}},
	}
	session, err := client.Connect(context.Background(), transport, nil)
	if err != nil {
		t.Fatalf("connect MCP (%s): %v", role, err)
	}
	t.Cleanup(func() { _ = session.Close() })
	return session
}

func nombreHerramientas(t *testing.T, session *mcp.ClientSession) map[string]bool {
	t.Helper()
	res, err := session.ListTools(context.Background(), nil)
	if err != nil {
		t.Fatalf("ListTools: %v", err)
	}
	names := make(map[string]bool, len(res.Tools))
	for _, tool := range res.Tools {
		names[tool.Name] = true
	}
	return names
}

func llamarHerramienta(
	t *testing.T,
	session *mcp.ClientSession,
	nombre string,
	args map[string]any,
) *mcp.CallToolResult {
	t.Helper()
	if args == nil {
		args = map[string]any{}
	}
	res, err := session.CallTool(context.Background(), &mcp.CallToolParams{
		Name:      nombre,
		Arguments: args,
	})
	if err != nil {
		t.Fatalf("CallTool %s: %v", nombre, err)
	}
	return res
}

func textoErrorHerramienta(res *mcp.CallToolResult) string {
	var partes []string
	for _, c := range res.Content {
		if tc, ok := c.(*mcp.TextContent); ok {
			partes = append(partes, tc.Text)
		}
	}
	return strings.Join(partes, " ")
}

func exigirErrorHerramienta(t *testing.T, res *mcp.CallToolResult, fragmento string) {
	t.Helper()
	if !res.IsError {
		t.Fatalf("se esperaba error de herramienta; contenido: %s", textoErrorHerramienta(res))
	}
	texto := strings.ToLower(textoErrorHerramienta(res))
	if fragmento != "" && !strings.Contains(texto, strings.ToLower(fragmento)) {
		t.Fatalf("el error no contiene %q: %s", fragmento, texto)
	}
}

func decodificarSalida(t *testing.T, res *mcp.CallToolResult, dst any) {
	t.Helper()
	if res.IsError {
		t.Fatalf("la herramienta devolvió error: %s", textoErrorHerramienta(res))
	}
	if res.StructuredContent == nil {
		t.Fatalf("sin structuredContent; contenido: %s", textoErrorHerramienta(res))
	}
	raw, err := json.Marshal(res.StructuredContent)
	if err != nil {
		t.Fatalf("serializar structuredContent: %v", err)
	}
	if err := json.Unmarshal(raw, dst); err != nil {
		t.Fatalf("decodificar salida: %v (json=%s)", err, raw)
	}
}

func nombresVistas(vistas []db.Relacion) map[string]bool {
	out := make(map[string]bool, len(vistas))
	for _, v := range vistas {
		out[v.Nombre] = true
	}
	return out
}

func nombresColumnas(columnas []db.Columna) map[string]bool {
	out := make(map[string]bool, len(columnas))
	for _, c := range columnas {
		out[c.Columna] = true
	}
	return out
}

func probarAutenticacionHTTP(t *testing.T, env *entornoPrueba) {
	t.Helper()
	body := `{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"test","version":"1"}}}`
	hacer := func(token, origin string) int {
		req, err := http.NewRequest(http.MethodPost, env.endpoint, strings.NewReader(body))
		if err != nil {
			t.Fatalf("crear request: %v", err)
		}
		req.Header.Set("Content-Type", "application/json")
		if token != "" {
			req.Header.Set("Authorization", "Bearer "+token)
		}
		if origin != "" {
			req.Header.Set("Origin", origin)
		}
		resp, err := env.ts.Client().Do(req)
		if err != nil {
			t.Fatalf("POST /mcp: %v", err)
		}
		defer resp.Body.Close()
		return resp.StatusCode
	}

	if code := hacer("", ""); code != http.StatusUnauthorized {
		t.Fatalf("sin token: esperaba 401, obtuvo %d", code)
	}
	privAjena, _ := generarClaves(t)
	if code := hacer(firmarToken(t, privAjena, config.RolGerente, "atacante", 5*time.Minute), ""); code != http.StatusUnauthorized {
		t.Fatalf("firma ajena: esperaba 401, obtuvo %d", code)
	}
	expirado := firmarToken(t, env.priv, config.RolCliente, "1", -5*time.Minute)
	if code := hacer(expirado, ""); code != http.StatusUnauthorized {
		t.Fatalf("token expirado: esperaba 401, obtuvo %d", code)
	}
	valido := firmarToken(t, env.priv, config.RolCliente, "1", 5*time.Minute)
	if code := hacer(valido, "https://attacker.invalid"); code != http.StatusForbidden {
		t.Fatalf("origin inválido: esperaba 403, obtuvo %d", code)
	}
}

func probarDescubrimientoYHerramientas(t *testing.T, env *entornoPrueba) {
	t.Helper()
	cliente := env.sesion(t, config.RolCliente)
	farmaceutico := env.sesion(t, config.RolFarmaceutico)
	gerente := env.sesion(t, config.RolGerente)

	esperadasBase := []string{"listar_vistas", "describir_vista", "consultar"}
	for _, nombre := range esperadasBase {
		if !nombreHerramientas(t, cliente)[nombre] {
			t.Fatalf("cliente no ve la tool %s", nombre)
		}
		if !nombreHerramientas(t, farmaceutico)[nombre] {
			t.Fatalf("farmacéutico no ve la tool %s", nombre)
		}
		if !nombreHerramientas(t, gerente)[nombre] {
			t.Fatalf("gerente no ve la tool %s", nombre)
		}
	}
	if nombreHerramientas(t, cliente)["explicar_consulta"] {
		t.Fatal("el cliente no debe ver explicar_consulta")
	}
	if nombreHerramientas(t, farmaceutico)["explicar_consulta"] {
		t.Fatal("el farmacéutico no debe ver explicar_consulta")
	}
	if !nombreHerramientas(t, gerente)["explicar_consulta"] {
		t.Fatal("el gerente debe ver explicar_consulta")
	}

	resLista, err := cliente.ListResources(context.Background(), nil)
	if err != nil {
		t.Fatalf("ListResources: %v", err)
	}
	if len(resLista.Resources) != 1 || resLista.Resources[0].URI != "bd://vistas" {
		t.Fatalf("resources fijos inesperados: %+v", resLista.Resources)
	}
	tmpl, err := cliente.ListResourceTemplates(context.Background(), nil)
	if err != nil {
		t.Fatalf("ListResourceTemplates: %v", err)
	}
	if len(tmpl.ResourceTemplates) != 1 || tmpl.ResourceTemplates[0].URITemplate != "bd://vistas/{nombre}" {
		t.Fatalf("plantillas inesperadas: %+v", tmpl.ResourceTemplates)
	}
	prompts, err := cliente.ListPrompts(context.Background(), nil)
	if err != nil {
		t.Fatalf("ListPrompts: %v", err)
	}
	if len(prompts.Prompts) != 1 || prompts.Prompts[0].Name != "pregunta_a_sql" {
		t.Fatalf("prompts inesperados: %+v", prompts.Prompts)
	}

	// listar_vistas: el cliente solo debe ver la vista pública.
	var listaCliente mcpserver.ListarVistasOutput
	decodificarSalida(t, llamarHerramienta(t, cliente, "listar_vistas", nil), &listaCliente)
	if listaCliente.Total != 1 || !nombresVistas(listaCliente.Vistas)["vista_catalogo_publico"] {
		t.Fatalf("vistas del cliente inesperadas: %+v", listaCliente.Vistas)
	}

	// listar_vistas: el farmacéutico ve catálogo, inventario y sucursales.
	var listaFarmaceutico mcpserver.ListarVistasOutput
	decodificarSalida(t, llamarHerramienta(t, farmaceutico, "listar_vistas", nil), &listaFarmaceutico)
	vistasFarm := nombresVistas(listaFarmaceutico.Vistas)
	for _, esperada := range []string{"vista_catalogo_farmaceutico", "vista_inventario_sucursal", "vista_sucursal"} {
		if !vistasFarm[esperada] {
			t.Fatalf("falta %s en las vistas del farmacéutico: %+v", esperada, listaFarmaceutico.Vistas)
		}
	}
	for _, prohibida := range []string{"venta", "cliente", "producto", "usuario_app"} {
		if vistasFarm[prohibida] {
			t.Fatalf("el farmacéutico no debe ver %s", prohibida)
		}
	}

	// listar_vistas: el gerente ve todas las tablas y vistas.
	var listaGerente mcpserver.ListarVistasOutput
	decodificarSalida(t, llamarHerramienta(t, gerente, "listar_vistas", nil), &listaGerente)
	vistasGer := nombresVistas(listaGerente.Vistas)
	for _, esperada := range []string{"venta", "cliente", "producto", "venta", "vista_catalogo_publico", "vista_inventario_actual"} {
		if !vistasGer[esperada] {
			t.Fatalf("falta %s en las vistas del gerente: %+v", esperada, listaGerente.Vistas)
		}
	}
	if vistasGer["usuario_app"] {
		t.Fatal("el gerente no debe ver usuario_app (hashes de contraseña)")
	}

	// describir_vista: columnas exactas de la vista pública.
	var defPublica db.DefinicionVista
	decodificarSalida(t, llamarHerramienta(t, cliente, "describir_vista", map[string]any{
		"nombre": "vista_catalogo_publico",
	}), &defPublica)
	cols := nombresColumnas(defPublica.Columnas)
	for _, esperada := range []string{"producto", "presentacion", "precio_venta", "disponible"} {
		if !cols[esperada] {
			t.Fatalf("falta la columna %s en la vista pública: %+v", esperada, defPublica.Columnas)
		}
	}
	for _, prohibida := range []string{"costo", "existencias", "laboratorio", "principio_activo"} {
		if cols[prohibida] {
			t.Fatalf("la vista pública no debe exponer %s", prohibida)
		}
	}

	// describir_vista de una tabla no visible: error.
	exigirErrorHerramienta(t, llamarHerramienta(t, cliente, "describir_vista", map[string]any{
		"nombre": "venta",
	}), "no tiene permiso")

	// consultar: el cliente no puede leer ventas ni catálogo base.
	exigirErrorHerramienta(t, llamarHerramienta(t, cliente, "consultar", map[string]any{
		"sql": "SELECT * FROM farmacia.venta",
	}), "permiso denegado")
	exigirErrorHerramienta(t, llamarHerramienta(t, cliente, "consultar", map[string]any{
		"sql": "SELECT * FROM farmacia.producto",
	}), "permiso denegado")

	// consultar: el farmacéutico no puede leer ventas ni clientes.
	exigirErrorHerramienta(t, llamarHerramienta(t, farmaceutico, "consultar", map[string]any{
		"sql": "SELECT * FROM farmacia.venta",
	}), "permiso denegado")
	exigirErrorHerramienta(t, llamarHerramienta(t, farmaceutico, "consultar", map[string]any{
		"sql": "SELECT * FROM farmacia.cliente",
	}), "permiso denegado")

	// consultar público y disponibilidad booleana.
	var publico mcpserver.ConsultarOutput
	decodificarSalida(t, llamarHerramienta(t, cliente, "consultar", map[string]any{
		"sql": "SELECT producto, disponible FROM farmacia.vista_catalogo_publico WHERE producto IN ('Paracetamol 500 mg', 'Jarabe para la tos') ORDER BY producto",
	}), &publico)
	if publico.NumFilas != 2 {
		t.Fatalf("filas públicas inesperadas: %+v", publico.Filas)
	}
	// Fecha más reciente del inventario: Ibuprofeno en Sucursal Norte tuvo 10
	// unidades el 2026-12-01 y 0 el 2026-12-10.
	var inventario mcpserver.ConsultarOutput
	decodificarSalida(t, llamarHerramienta(t, farmaceutico, "consultar", map[string]any{
		"sql": "SELECT existencias, fecha FROM farmacia.vista_inventario_sucursal WHERE producto = 'Ibuprofeno 400 mg' AND sucursal = 'Sucursal Norte'",
	}), &inventario)
	if inventario.NumFilas != 1 {
		t.Fatalf("inventario inesperado: %+v", inventario.Filas)
	}
	if fmt.Sprint(inventario.Filas[0][0]) != "0" {
		t.Fatalf("la vista debe usar el inventario más reciente (0), obtuvo %v", inventario.Filas[0][0])
	}
	if fmt.Sprint(inventario.Filas[0][1]) != "2026-12-10" {
		t.Fatalf("fecha inesperada: %v", inventario.Filas[0][1])
	}

	// consultar y explicar como gerente.
	var ventas mcpserver.ConsultarOutput
	decodificarSalida(t, llamarHerramienta(t, gerente, "consultar", map[string]any{
		"sql": "SELECT count(*) AS total FROM farmacia.venta",
	}), &ventas)
	if ventas.NumFilas != 1 || fmt.Sprint(ventas.Filas[0][0]) != "3" {
		t.Fatalf("conteo de ventas inesperado: %+v", ventas.Filas)
	}
	var explain mcpserver.ExplicarConsultaOutput
	decodificarSalida(t, llamarHerramienta(t, gerente, "explicar_consulta", map[string]any{
		"sql": "SELECT * FROM farmacia.venta",
	}), &explain)
	if strings.TrimSpace(explain.Plan) == "" || !strings.Contains(explain.Plan, "Scan") {
		t.Fatalf("plan inesperado: %q", explain.Plan)
	}

	// Solo SELECT: el validador y la base rechazan escrituras.
	exigirErrorHerramienta(t, llamarHerramienta(t, cliente, "consultar", map[string]any{
		"sql": "INSERT INTO farmacia.venta (fecha, sucursal_id, total) VALUES (now(), 1, 1)",
	}), "solo se permiten consultas SELECT")
	exigirErrorHerramienta(t, llamarHerramienta(t, cliente, "consultar", map[string]any{
		"sql": "SELECT 1; SELECT 2",
	}), "una sentencia")
	exigirErrorHerramienta(t, llamarHerramienta(t, gerente, "consultar", map[string]any{
		"sql": "UPDATE farmacia.venta SET total = 0",
	}), "solo se permiten consultas SELECT")
	exigirErrorHerramienta(t, llamarHerramienta(t, gerente, "consultar", map[string]any{
		"sql": "DROP TABLE farmacia.venta",
	}), "solo se permiten consultas SELECT")

	// La defensa del índice de DB impide que un rol no gerente explique.
	if _, err := env.manager.Explicar(context.Background(), config.RolCliente, "SELECT * FROM farmacia.venta"); err == nil {
		t.Fatal("Explicar debe rechazar al rol cliente aunque se invoque fuera de MCP")
	}
}

func probarRecursosYPrompt(t *testing.T, env *entornoPrueba) {
	t.Helper()
	cliente := env.sesion(t, config.RolCliente)
	ctx := context.Background()

	lectura, err := cliente.ReadResource(ctx, &mcp.ReadResourceParams{URI: "bd://vistas"})
	if err != nil {
		t.Fatalf("ReadResource bd://vistas: %v", err)
	}
	if len(lectura.Contents) != 1 {
		t.Fatalf("contenido de bd://vistas inesperado: %+v", lectura.Contents)
	}
	var payload struct {
		Rol    string        `json:"rol"`
		Total  int           `json:"total"`
		Vistas []db.Relacion `json:"vistas"`
	}
	if err := json.Unmarshal([]byte(lectura.Contents[0].Text), &payload); err != nil {
		t.Fatalf("decodificar bd://vistas: %v", err)
	}
	if payload.Rol != config.RolCliente || payload.Total != 1 {
		t.Fatalf("recurso bd://vistas inesperado: %+v", payload)
	}

	lecturaVista, err := cliente.ReadResource(ctx, &mcp.ReadResourceParams{
		URI: "bd://vistas/vista_catalogo_publico",
	})
	if err != nil {
		t.Fatalf("ReadResource plantilla: %v", err)
	}
	var def db.DefinicionVista
	if err := json.Unmarshal([]byte(lecturaVista.Contents[0].Text), &def); err != nil {
		t.Fatalf("decodificar definición: %v", err)
	}
	if def.Nombre != "vista_catalogo_publico" || len(def.Columnas) != 4 {
		t.Fatalf("definición inesperada: %+v", def)
	}

	if _, err := cliente.ReadResource(ctx, &mcp.ReadResourceParams{URI: "bd://vistas/venta"}); err == nil {
		t.Fatal("el cliente no debe poder leer la plantilla de venta")
	}

	prompt, err := cliente.GetPrompt(ctx, &mcp.GetPromptParams{
		Name:      "pregunta_a_sql",
		Arguments: map[string]string{"pregunta": "¿Cuántos productos hay?"},
	})
	if err != nil {
		t.Fatalf("GetPrompt: %v", err)
	}
	if len(prompt.Messages) != 1 {
		t.Fatalf("mensajes de prompt inesperados: %+v", prompt.Messages)
	}
	if tc, ok := prompt.Messages[0].Content.(*mcp.TextContent); !ok || !strings.Contains(tc.Text, "listar_vistas") {
		t.Fatalf("texto de prompt inesperado: %+v", prompt.Messages[0].Content)
	}
	if _, err := cliente.GetPrompt(ctx, &mcp.GetPromptParams{
		Name:      "pregunta_a_sql",
		Arguments: map[string]string{},
	}); err == nil {
		t.Fatal("el prompt debe exigir el argumento pregunta")
	}
}

func probarLimitesYTiempo(t *testing.T, env *entornoPrueba) {
	t.Helper()
	gerente := env.sesion(t, config.RolGerente)

	var defecto mcpserver.ConsultarOutput
	decodificarSalida(t, llamarHerramienta(t, gerente, "consultar", map[string]any{
		"sql": "SELECT generate_series(1, 150) AS n",
	}), &defecto)
	if defecto.LimiteAplicado != 100 || defecto.NumFilas != 100 || !defecto.Truncado {
		t.Fatalf("límite por defecto inesperado: limit=%d filas=%d truncado=%v",
			defecto.LimiteAplicado, defecto.NumFilas, defecto.Truncado)
	}

	var limite5 mcpserver.ConsultarOutput
	decodificarSalida(t, llamarHerramienta(t, gerente, "consultar", map[string]any{
		"sql":    "SELECT generate_series(1, 10) AS n",
		"limite": 5,
	}), &limite5)
	if limite5.LimiteAplicado != 5 || limite5.NumFilas != 5 || !limite5.Truncado {
		t.Fatalf("límite explícito inesperado: %+v", limite5)
	}

	var maximo mcpserver.ConsultarOutput
	decodificarSalida(t, llamarHerramienta(t, gerente, "consultar", map[string]any{
		"sql":    "SELECT generate_series(1, 600) AS n",
		"limite": 1000,
	}), &maximo)
	if maximo.LimiteAplicado != 500 || maximo.NumFilas != 500 || !maximo.Truncado {
		t.Fatalf("el límite máximo no se respetó: limit=%d filas=%d truncado=%v",
			maximo.LimiteAplicado, maximo.NumFilas, maximo.Truncado)
	}

	// QueryTimeout de la prueba = 2s; pg_sleep(4) debe cortarse.
	inicio := time.Now()
	res := llamarHerramienta(t, gerente, "consultar", map[string]any{
		"sql": "SELECT pg_sleep(4)",
	})
	exigirErrorHerramienta(t, res, "tiempo máximo")
	if time.Since(inicio) > 6*time.Second {
		t.Fatalf("el timeout tardó demasiado: %s", time.Since(inicio))
	}
}

func probarPermisosPostgreSQL(t *testing.T, env *entornoPrueba) {
	t.Helper()
	ctx := context.Background()
	conectar := func(rol string) *pgx.Conn {
		t.Helper()
		u := *env.baseURL
		u.User = url.UserPassword(rol, env.passwords[rol])
		u.Path = "/" + env.dbName
		conn, err := pgx.Connect(ctx, u.String())
		if err != nil {
			t.Fatalf("conectar como %s: %v", rol, err)
		}
		t.Cleanup(func() { _ = conn.Close(context.Background()) })
		return conn
	}
	debeFallar := func(conn *pgx.Conn, sql string) {
		t.Helper()
		if _, err := conn.Exec(ctx, sql); err == nil {
			t.Fatalf("se esperaba error de permisos para: %s", sql)
		}
	}
	contar := func(conn *pgx.Conn, sql string) int64 {
		t.Helper()
		var n int64
		if err := conn.QueryRow(ctx, sql).Scan(&n); err != nil {
			t.Fatalf("consulta permitida falló (%s): %v", sql, err)
		}
		return n
	}

	cliente := conectar("robotin_cliente")
	if _, err := cliente.Exec(ctx, "SELECT count(*) FROM farmacia.venta"); err == nil {
		t.Fatal("robotin_cliente pudo leer venta")
	}
	if _, err := cliente.Exec(ctx, "SELECT count(*) FROM farmacia.producto"); err == nil {
		t.Fatal("robotin_cliente pudo leer producto")
	}
	if n := contar(cliente, "SELECT count(*) FROM farmacia.vista_catalogo_publico"); n != 4 {
		t.Fatalf("vista pública: %d filas, esperaba 4", n)
	}
	debeFallar(cliente, "INSERT INTO farmacia.venta (fecha, sucursal_id, total) VALUES (now(), 1, 1)")

	farmaceutico := conectar("robotin_farmaceutico")
	if _, err := farmaceutico.Exec(ctx, "SELECT count(*) FROM farmacia.venta"); err == nil {
		t.Fatal("robotin_farmaceutico pudo leer venta")
	}
	if _, err := farmaceutico.Exec(ctx, "SELECT count(*) FROM farmacia.cliente"); err == nil {
		t.Fatal("robotin_farmaceutico pudo leer cliente")
	}
	if n := contar(farmaceutico, "SELECT count(*) FROM farmacia.vista_inventario_sucursal"); n != 7 {
		t.Fatalf("inventario: %d filas, esperaba 7", n)
	}

	gerente := conectar("robotin_gerente")
	if n := contar(gerente, "SELECT count(*) FROM farmacia.venta"); n != 3 {
		t.Fatalf("gerente: %d ventas, esperaba 3", n)
	}
	if n := contar(gerente, "SELECT count(*) FROM farmacia.cliente"); n != 2 {
		t.Fatalf("gerente: %d clientes, esperaba 2", n)
	}
	debeFallar(gerente, "INSERT INTO farmacia.venta (fecha, sucursal_id, total) VALUES (now(), 1, 1)")
	debeFallar(gerente, "CREATE TABLE farmacia.no_permitida (id int)")
	if _, err := gerente.Exec(ctx, "SELECT hash_contrasena FROM farmacia.usuario_app"); err == nil {
		t.Fatal("robotin_gerente pudo leer los hashes de usuario_app")
	}

	authUser := conectar("robotin_auth")
	if n := contar(authUser, "SELECT count(*) FROM farmacia.usuario_app"); n != 0 {
		t.Fatalf("auth: %d usuarios, esperaba 0", n)
	}
	if _, err := authUser.Exec(ctx, "SELECT count(*) FROM farmacia.venta"); err == nil {
		t.Fatal("robotin_auth pudo leer venta")
	}

	for _, rol := range []string{
		"robotin_auth", "robotin_cliente", "robotin_farmaceutico", "robotin_gerente",
	} {
		var super, bypass bool
		if err := gerente.QueryRow(ctx,
			"SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = $1", rol,
		).Scan(&super, &bypass); err != nil {
			t.Fatalf("leer atributos de %s: %v", rol, err)
		}
		if super || bypass {
			t.Fatalf("el rol %s no debe ser superusuario ni bypassrls", rol)
		}
		var propios int64
		if err := gerente.QueryRow(ctx, `
SELECT count(*)
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'farmacia'
  AND pg_get_userbyid(c.relowner) = $1`, rol).Scan(&propios); err != nil {
			t.Fatalf("leer propiedad de objetos de %s: %v", rol, err)
		}
		if propios != 0 {
			t.Fatalf("el rol %s es dueño de %d objetos en public", rol, propios)
		}
	}
}

func probarReusoSesionConOtroToken(t *testing.T, env *entornoPrueba) {
	t.Helper()
	tokenGerente := firmarToken(t, env.priv, config.RolGerente, "gerente-1", 5*time.Minute)
	tokenCliente := firmarToken(t, env.priv, config.RolCliente, "cliente-1", 5*time.Minute)

	enviar := func(token, sessionID, body string) (*http.Response, map[string]any) {
		t.Helper()
		req, err := http.NewRequest(http.MethodPost, env.endpoint, strings.NewReader(body))
		if err != nil {
			t.Fatalf("crear petición: %v", err)
		}
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("Accept", "application/json, text/event-stream")
		if token != "" {
			req.Header.Set("Authorization", "Bearer "+token)
		}
		if sessionID != "" {
			req.Header.Set("Mcp-Session-Id", sessionID)
		}
		resp, err := http.DefaultClient.Do(req)
		if err != nil {
			t.Fatalf("enviar petición MCP: %v", err)
		}
		var payload map[string]any
		_ = json.NewDecoder(resp.Body).Decode(&payload)
		_ = resp.Body.Close()
		return resp, payload
	}

	initBody := `{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"test-session-reuse","version":"1.0"}}}`
	resp, _ := enviar(tokenGerente, "", initBody)
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("initialize gerente: HTTP %d, esperaba 200", resp.StatusCode)
	}
	sessionID := resp.Header.Get("Mcp-Session-Id")
	if sessionID == "" {
		// En modo stateless no se emite Mcp-Session-Id; aun así simulamos un
		// cliente que intenta reutilizar un ID de sesión arbitrario del gerente.
		sessionID = "sesion-gerente-simulada-12345"
	}

	// 1. Mismo Mcp-Session-Id SIN token -> 401
	respSinToken, _ := enviar("", sessionID, `{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"listar_vistas","arguments":{}}}`)
	if respSinToken.StatusCode != http.StatusUnauthorized {
		t.Fatalf("reuso sin token: HTTP %d, esperaba 401", respSinToken.StatusCode)
	}

	// 2. Mismo Mcp-Session-Id con token de CLIENTE -> listar_vistas devuelve solo vista_catalogo_publico
	respListar, bodyListar := enviar(tokenCliente, sessionID, `{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"listar_vistas","arguments":{}}}`)
	if respListar.StatusCode != http.StatusOK {
		t.Fatalf("reuso listar_vistas con token cliente: HTTP %d", respListar.StatusCode)
	}
	rawListar, _ := json.Marshal(bodyListar)
	textoListar := string(rawListar)
	if !strings.Contains(textoListar, `"rol":"cliente"`) && !strings.Contains(textoListar, `"rol": "cliente"`) {
		t.Fatalf("la sesión filtró el rol del gerente al listar vistas: %s", textoListar)
	}
	if strings.Contains(textoListar, `"venta"`) {
		t.Fatalf("el cliente vio la tabla venta reutilizando la sesión del gerente: %s", textoListar)
	}

	// 3. Mismo Mcp-Session-Id con token de CLIENTE intentando SELECT * FROM farmacia.venta -> error
	respVenta, bodyVenta := enviar(tokenCliente, sessionID, `{"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"consultar","arguments":{"sql":"SELECT * FROM farmacia.venta LIMIT 1"}}}`)
	if respVenta.StatusCode != http.StatusOK {
		t.Fatalf("reuso consultar venta: HTTP %d", respVenta.StatusCode)
	}
	rawVenta, _ := json.Marshal(bodyVenta)
	if !strings.Contains(string(rawVenta), `"isError":true`) {
		t.Fatalf("cliente pudo leer venta reutilizando la sesión del gerente: %s", string(rawVenta))
	}

	// 4. Mismo Mcp-Session-Id con token de CLIENTE intentando explicar_consulta (tool de gerente) -> error
	respExplicar, bodyExplicar := enviar(tokenCliente, sessionID, `{"jsonrpc":"2.0","id":5,"method":"tools/call","params":{"name":"explicar_consulta","arguments":{"sql":"SELECT 1"}}}`)
	if respExplicar.StatusCode != http.StatusOK {
		t.Fatalf("reuso explicar_consulta: HTTP %d", respExplicar.StatusCode)
	}
	rawExplicar, _ := json.Marshal(bodyExplicar)
	if !strings.Contains(string(rawExplicar), `"isError":true`) && !strings.Contains(string(rawExplicar), `"error"`) {
		t.Fatalf("cliente pudo ejecutar explicar_consulta reutilizando la sesión del gerente: %s", string(rawExplicar))
	}
}