package config

import (
	"fmt"
	"os"
	"path/filepath"
	"strconv"
	"strings"
)

// Config contiene la configuración de ejecución de soporte-mcp leída de variables de entorno.
type Config struct {
	Host             string
	Port             int
	MCPPath          string
	JWTAlgorithm     string
	JWTPublicKey     string
	JWTPublicKeyPath string
	JWTSecret        string
	JWTIssuer        string
	JWTAudience      string
	AllowedOrigins   []string
	OllamaURL        string
	OllamaEmbedModel string
	DocsDir          string
	IndexPath        string
	RAGMinScore      float64
	RAGChunkSize     int
}

// LoadFromEnv carga Config aplicando valores por defecto seguros.
func LoadFromEnv() Config {
	return Config{
		Host:             envOr("HOST", "0.0.0.0"),
		Port:             envInt("PORT", 8002),
		MCPPath:          envOr("MCP_PATH", "/mcp"),
		JWTAlgorithm:     strings.ToUpper(envOr("JWT_ALGORITHM", "RS256")),
		JWTPublicKey:     os.Getenv("JWT_PUBLIC_KEY"),
		JWTPublicKeyPath: os.Getenv("JWT_PUBLIC_KEY_PATH"),
		JWTSecret:        os.Getenv("JWT_SECRET"),
		JWTIssuer:        strings.TrimSpace(os.Getenv("JWT_ISSUER")),
		JWTAudience:      strings.TrimSpace(os.Getenv("JWT_AUDIENCE")),
		AllowedOrigins:   splitCSV(envOr("ALLOWED_ORIGINS", "http://localhost:*,http://127.0.0.1:*,http://[::1]:*")),
		OllamaURL:        strings.TrimRight(envOr("OLLAMA_URL", "http://localhost:11434"), "/"),
		OllamaEmbedModel: envOr("OLLAMA_EMBED_MODEL", "nomic-embed-text"),
		DocsDir:          filepath.Clean(envOr("SOPORTE_DOCS_DIR", "./docs")),
		IndexPath:        filepath.Clean(envOr("SOPORTE_INDEX_PATH", "./data/index.json")),
		RAGMinScore:      envFloat("RAG_MIN_SCORE", 0.55),
		RAGChunkSize:     envInt("RAG_CHUNK_SIZE", 800),
	}
}

// ResolveVerificationKey devuelve la clave PEM pública (RS256) o secreto compartido (HS256).
func (c Config) ResolveVerificationKey() ([]byte, error) {
	switch c.JWTAlgorithm {
	case "RS256":
		if strings.TrimSpace(c.JWTPublicKey) != "" {
			normalized := strings.ReplaceAll(c.JWTPublicKey, `\n`, "\n")
			return []byte(strings.TrimSpace(normalized)), nil
		}
		if strings.TrimSpace(c.JWTPublicKeyPath) != "" {
			raw, err := os.ReadFile(strings.TrimSpace(c.JWTPublicKeyPath))
			if err != nil {
				return nil, fmt.Errorf("no se pudo leer JWT_PUBLIC_KEY_PATH (%s): %w", c.JWTPublicKeyPath, err)
			}
			return raw, nil
		}
		return nil, fmt.Errorf("se requiere JWT_PUBLIC_KEY o JWT_PUBLIC_KEY_PATH para RS256")
	case "HS256":
		if strings.TrimSpace(c.JWTSecret) == "" {
			return nil, fmt.Errorf("se requiere JWT_SECRET cuando JWT_ALGORITHM=HS256")
		}
		return []byte(c.JWTSecret), nil
	default:
		return nil, fmt.Errorf("algoritmo JWT no soportado: %s", c.JWTAlgorithm)
	}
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

func envFloat(key string, fallback float64) float64 {
	if v := strings.TrimSpace(os.Getenv(key)); v != "" {
		if f, err := strconv.ParseFloat(v, 64); err == nil {
			return f
		}
	}
	return fallback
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
