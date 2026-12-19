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
	JWTAlgorithm     string
	JWTPublicKey     string
	JWTPublicKeyPath string
	JWTIssuers       []string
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
		JWTAlgorithm:     strings.ToUpper(envOr("JWT_ALGORITHM", "RS256")),
		JWTPublicKey:     os.Getenv("JWT_PUBLIC_KEY"),
		JWTPublicKeyPath: strings.TrimSpace(os.Getenv("JWT_PUBLIC_KEY_PATH")),
		JWTIssuers:       splitCSV(os.Getenv("JWT_ISSUER")),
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
	if _, err := cfg.ResolvePublicKey(); err != nil {
		return Config{}, err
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

// ResolvePublicKey devuelve la clave pública PEM para verificar los JWT RS256.
func (c Config) ResolvePublicKey() ([]byte, error) {
	if strings.TrimSpace(c.JWTPublicKey) != "" {
		normalized := strings.ReplaceAll(c.JWTPublicKey, `\n`, "\n")
		return []byte(strings.TrimSpace(normalized)), nil
	}
	if strings.TrimSpace(c.JWTPublicKeyPath) != "" {
		raw, err := os.ReadFile(strings.TrimSpace(c.JWTPublicKeyPath))
		if err != nil {
			return nil, fmt.Errorf("no se pudo leer JWT_PUBLIC_KEY_PATH: %w", err)
		}
		return raw, nil
	}
	return nil, fmt.Errorf("se requiere JWT_PUBLIC_KEY o JWT_PUBLIC_KEY_PATH para validar JWT RS256")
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