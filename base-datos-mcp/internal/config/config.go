package config

import (
	"fmt"
	"os"
	"strconv"
	"strings"
	"time"
)

const (
	RolCliente      = "cliente"
	RolFarmaceutico = "farmaceutico"
	RolGerente      = "gerente"
)

// RolesDevueltos son los roles de Robotín que tienen acceso a este servidor.
var RolesDevueltos = []string{RolCliente, RolFarmaceutico, RolGerente}

// RoleDBConfig contiene las credenciales de conexión de un rol. Se excluye de
// cualquier salida de log a propósito.
type RoleDBConfig struct {
	User     string
	Password string
	DSN      string
}

// DBConfig agrupa la configuración de PostgreSQL y los límites de consulta.
type DBConfig struct {
	Host           string
	Port           int
	Database       string
	Schema         string
	SSLMode        string
	Roles          map[string]RoleDBConfig
	MaxConns       int32
	ConnectTimeout time.Duration
	QueryTimeout   time.Duration
	MaxRows        int
	DefaultLimit   int
	MaxSQLLength   int
}

// Config es la configuración completa del servidor MCP.
type Config struct {
	Host             string
	Port             int
	MCPPath          string
	JSONResponse     bool
	AllowedOrigins   []string
	JWTAlgorithm              string
	JWTPublicKey              string
	JWTPublicKeyPath          string
	JWTPublicKeyRobotin       string
	JWTPublicKeyRobotinPath   string
	JWTPublicKeyMarketing     string
	JWTPublicKeyMarketingPath string
	JWTPublicKeyMedicina      string
	JWTPublicKeyMedicinaPath  string
	JWTIssuers                []string
	JWTAudience      string
	JWTLeeway        time.Duration
	DB               DBConfig
}

// Load lee la configuración del entorno y valida los valores básicos.
func Load() (Config, error) {
	cfg := Config{
		Host:             envOr("HOST", "0.0.0.0"),
		Port:             envInt("PORT", 8004),
		MCPPath:          envOr("MCP_PATH", "/mcp"),
		JSONResponse:     envBool("MCP_JSON_RESPONSE", true),
		AllowedOrigins:   splitCSV(envOr("ALLOWED_ORIGINS", "http://localhost:*,http://127.0.0.1:*,http://[::1]:*")),
		JWTAlgorithm:              strings.ToUpper(envOr("JWT_ALGORITHM", "RS256")),
		JWTPublicKey:              os.Getenv("JWT_PUBLIC_KEY"),
		JWTPublicKeyPath:          strings.TrimSpace(os.Getenv("JWT_PUBLIC_KEY_PATH")),
		JWTPublicKeyRobotin:       os.Getenv("JWT_PUBLIC_KEY_ROBOTIN"),
		JWTPublicKeyRobotinPath:   strings.TrimSpace(os.Getenv("JWT_PUBLIC_KEY_ROBOTIN_PATH")),
		JWTPublicKeyMarketing:     os.Getenv("JWT_PUBLIC_KEY_MARKETING"),
		JWTPublicKeyMarketingPath: strings.TrimSpace(os.Getenv("JWT_PUBLIC_KEY_MARKETING_PATH")),
		JWTPublicKeyMedicina:      os.Getenv("JWT_PUBLIC_KEY_MEDICINA"),
		JWTPublicKeyMedicinaPath:  strings.TrimSpace(os.Getenv("JWT_PUBLIC_KEY_MEDICINA_PATH")),
		JWTIssuers:                splitCSV(os.Getenv("JWT_ISSUER")),
		JWTAudience:      strings.TrimSpace(os.Getenv("JWT_AUDIENCE")),
		JWTLeeway:        time.Duration(envInt("JWT_LEEWAY_SECONDS", 30)) * time.Second,
		DB: DBConfig{
			Host:           envOr("DB_HOST", "localhost"),
			Port:           envInt("DB_PORT", 5432),
			Database:       envOr("DB_NAME", "robotin_farmacia"),
			Schema:         envOr("DB_SCHEMA", "farmacia"),
			SSLMode:        envOr("DB_SSLMODE", "disable"),
			Roles:          loadRoleConfigs(),
			MaxConns:       int32(envInt("DB_MAX_CONNS", 5)),
			ConnectTimeout: time.Duration(envInt("DB_CONNECT_TIMEOUT_SECONDS", 5)) * time.Second,
			QueryTimeout:   time.Duration(envInt("DB_QUERY_TIMEOUT_SECONDS", 5)) * time.Second,
			MaxRows:        envInt("DB_MAX_ROWS", 500),
			DefaultLimit:   envInt("DB_DEFAULT_LIMIT", 100),
			MaxSQLLength:   envInt("DB_MAX_SQL_LENGTH", 20000),
		},
	}

	if cfg.JWTAlgorithm != "RS256" {
		return Config{}, fmt.Errorf("JWT_ALGORITHM no soportado: %q (se requiere RS256)", cfg.JWTAlgorithm)
	}
	if cfg.Port <= 0 || cfg.Port > 65535 {
		return Config{}, fmt.Errorf("PORT inválido: %d", cfg.Port)
	}
	if !strings.HasPrefix(cfg.MCPPath, "/") {
		return Config{}, fmt.Errorf("MCP_PATH debe comenzar con '/': %q", cfg.MCPPath)
	}
	if cfg.DB.MaxRows <= 0 {
		return Config{}, fmt.Errorf("DB_MAX_ROWS debe ser mayor que cero")
	}
	if !esIdentificador(cfg.DB.Schema) {
		return Config{}, fmt.Errorf("DB_SCHEMA inválido: %q (solo letras, números y guion bajo)", cfg.DB.Schema)
	}
	if cfg.DB.DefaultLimit <= 0 || cfg.DB.DefaultLimit > cfg.DB.MaxRows {
		return Config{}, fmt.Errorf("DB_DEFAULT_LIMIT debe estar entre 1 y DB_MAX_ROWS (%d)", cfg.DB.MaxRows)
	}
	if cfg.DB.QueryTimeout <= 0 {
		return Config{}, fmt.Errorf("DB_QUERY_TIMEOUT_SECONDS debe ser mayor que cero")
	}
	if cfg.DB.MaxSQLLength < 1 {
		return Config{}, fmt.Errorf("DB_MAX_SQL_LENGTH debe ser mayor que cero")
	}
	if cfg.HasDefaultPublicKey() {
		if _, err := cfg.ResolvePublicKey(); err != nil {
			return Config{}, err
		}
	}
	keysByKID, err := cfg.ResolvePublicKeysByKID()
	if err != nil {
		return Config{}, err
	}
	if !cfg.HasDefaultPublicKey() && len(keysByKID) == 0 {
		return Config{}, fmt.Errorf("se requiere JWT_PUBLIC_KEY o JWT_PUBLIC_KEY_PATH para validar JWT RS256")
	}
	return cfg, nil
}

func loadRoleConfigs() map[string]RoleDBConfig {
	return map[string]RoleDBConfig{
		RolCliente: {
			User:     envOr("DB_USER_CLIENTE", "robotin_cliente"),
			Password: os.Getenv("DB_PASSWORD_CLIENTE"),
			DSN:      strings.TrimSpace(os.Getenv("DB_DSN_CLIENTE")),
		},
		RolFarmaceutico: {
			User:     envOr("DB_USER_FARMACEUTICO", "robotin_farmaceutico"),
			Password: os.Getenv("DB_PASSWORD_FARMACEUTICO"),
			DSN:      strings.TrimSpace(os.Getenv("DB_DSN_FARMACEUTICO")),
		},
		RolGerente: {
			User:     envOr("DB_USER_GERENTE", "robotin_gerente"),
			Password: os.Getenv("DB_PASSWORD_GERENTE"),
			DSN:      strings.TrimSpace(os.Getenv("DB_DSN_GERENTE")),
		},
	}
}

// HasDefaultPublicKey indica si existe una clave pública por defecto configurada.
func (c Config) HasDefaultPublicKey() bool {
	return strings.TrimSpace(c.JWTPublicKey) != "" || strings.TrimSpace(c.JWTPublicKeyPath) != ""
}

// ResolvePublicKey devuelve la clave pública PEM para verificar los JWT RS256.
func (c Config) ResolvePublicKey() ([]byte, error) {
	pemBytes, ok, err := resolvePEM(c.JWTPublicKey, c.JWTPublicKeyPath, "JWT_PUBLIC_KEY_PATH")
	if err != nil {
		return nil, err
	}
	if !ok {
		return nil, fmt.Errorf("se requiere JWT_PUBLIC_KEY o JWT_PUBLIC_KEY_PATH para validar JWT RS256")
	}
	return pemBytes, nil
}

// ResolvePublicKeysByKID devuelve las claves públicas PEM configuradas por kid.
func (c Config) ResolvePublicKeysByKID() (map[string][]byte, error) {
	keys := make(map[string][]byte)

	if pemBytes, ok, err := resolvePEM(c.JWTPublicKeyRobotin, c.JWTPublicKeyRobotinPath, "JWT_PUBLIC_KEY_ROBOTIN_PATH"); err != nil {
		return nil, err
	} else if ok {
		keys["robotin-mcp-client"] = pemBytes
	}

	if pemBytes, ok, err := resolvePEM(c.JWTPublicKeyMarketing, c.JWTPublicKeyMarketingPath, "JWT_PUBLIC_KEY_MARKETING_PATH"); err != nil {
		return nil, err
	} else if ok {
		keys["robotin-mcp-marketing"] = pemBytes
	}

	if pemBytes, ok, err := resolvePEM(c.JWTPublicKeyMedicina, c.JWTPublicKeyMedicinaPath, "JWT_PUBLIC_KEY_MEDICINA_PATH"); err != nil {
		return nil, err
	} else if ok {
		keys["robotin-mcp-medicina"] = pemBytes
		keys["medicina-mcp"] = pemBytes
	}

	return keys, nil
}

func resolvePEM(inline, path, envPathName string) ([]byte, bool, error) {
	if strings.TrimSpace(inline) != "" {
		normalized := strings.ReplaceAll(inline, `\n`, "\n")
		return []byte(strings.TrimSpace(normalized)), true, nil
	}
	if strings.TrimSpace(path) != "" {
		raw, err := os.ReadFile(strings.TrimSpace(path))
		if err != nil {
			return nil, false, fmt.Errorf("no se pudo leer %s: %w", envPathName, err)
		}
		return raw, true, nil
	}
	return nil, false, nil
}

// RoleDBConfigFor devuelve la configuración de base de datos de un rol.
func (c DBConfig) RoleDBConfigFor(role string) (RoleDBConfig, bool) {
	rc, ok := c.Roles[role]
	return rc, ok
}

// esIdentificador acepta nombres simples de esquema: letras, números y "_".
func esIdentificador(s string) bool {
	if s == "" {
		return false
	}
	for i := 0; i < len(s); i++ {
		c := s[i]
		if (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || c == '_' {
			continue
		}
		if i > 0 && c >= '0' && c <= '9' {
			continue
		}
		return false
	}
	return true
}

func envOr(key, fallback string) string {
	if v := strings.TrimSpace(os.Getenv(key)); v != "" {
		return v
	}
	return fallback
}

func envInt(key string, fallback int) int {
	if v := strings.TrimSpace(os.Getenv(key)); v != "" {
		if n, err := strconv.Atoi(v); err == nil {
			return n
		}
	}
	return fallback
}

func envBool(key string, fallback bool) bool {
	v := strings.ToLower(strings.TrimSpace(os.Getenv(key)))
	if v == "" {
		return fallback
	}
	switch v {
	case "1", "true", "yes", "si", "sí", "on":
		return true
	case "0", "false", "no", "off":
		return false
	default:
		return fallback
	}
}

func splitCSV(raw string) []string {
	parts := strings.Split(raw, ",")
	out := make([]string, 0, len(parts))
	for _, p := range parts {
		if trimmed := strings.TrimSpace(p); trimmed != "" {
			out = append(out, trimmed)
		}
	}
	return out
}