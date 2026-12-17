package auth

import (
	"context"
	"crypto/rsa"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"strings"
	"time"

	"github.com/golang-jwt/jwt/v5"
)

type ctxKey string

const claimsContextKey ctxKey = "soporte_mcp_claims"

// Claims representa la identidad autenticada firmada en el JWT de Robotín.
type Claims struct {
	Sub        string
	Username   string
	Role       string
	ClienteID  *int
	SucursalID *int
	Issuer     string
	JTI        string
}

// Verifier valida tokens JWT (RS256/HS256) y orígenes permitidos.
type Verifier struct {
	algorithm      string
	rsaPublicKey   *rsa.PublicKey
	hmacSecret     []byte
	issuer         string
	audience       string
	allowedOrigins []string
}

type rawClaims struct {
	Username   string `json:"username"`
	Role       string `json:"role"`
	ClienteID  *int   `json:"cliente_id"`
	SucursalID *int   `json:"sucursal_id"`
	jwt.RegisteredClaims
}

// NewVerifier construye un validador JWT con clave pública PEM (RS256) o secreto HS256.
func NewVerifier(algorithm string, keyBytes []byte, issuer, audience string, allowedOrigins []string) (*Verifier, error) {
	alg := strings.ToUpper(strings.TrimSpace(algorithm))
	v := &Verifier{
		algorithm:      alg,
		issuer:         strings.TrimSpace(issuer),
		audience:       strings.TrimSpace(audience),
		allowedOrigins: allowedOrigins,
	}
	switch alg {
	case "RS256":
		pub, err := jwt.ParseRSAPublicKeyFromPEM(keyBytes)
		if err != nil {
			return nil, fmt.Errorf("clave pública RSA inválida: %w", err)
		}
		v.rsaPublicKey = pub
	case "HS256":
		if len(keyBytes) == 0 {
			return nil, errors.New("secreto HS256 vacío")
		}
		v.hmacSecret = keyBytes
	default:
		return nil, fmt.Errorf("algoritmo JWT no soportado: %s", alg)
	}
	return v, nil
}

// ContextWithClaims asocia los claims verificados al contexto de la petición.
func ContextWithClaims(ctx context.Context, claims Claims) context.Context {
	return context.WithValue(ctx, claimsContextKey, claims)
}

// ClaimsFromContext extrae los claims verificados del contexto actual.
func ClaimsFromContext(ctx context.Context) (Claims, bool) {
	claims, ok := ctx.Value(claimsContextKey).(Claims)
	return claims, ok
}

// IsOriginAllowed comprueba el encabezado Origin cuando está presente.
func IsOriginAllowed(origin string, allowed []string) bool {
	if strings.TrimSpace(origin) == "" {
		return true
	}
	for _, pattern := range allowed {
		if pattern == "*" || origin == pattern {
			return true
		}
		if strings.HasSuffix(pattern, ":*") {
			prefix := strings.TrimSuffix(pattern, ":*")
			if origin == prefix || strings.HasPrefix(origin, prefix+":") {
				return true
			}
		}
	}
	return false
}

// ValidateToken decodifica y valida firma, tiempos y claims obligatorios del JWT.
func (v *Verifier) ValidateToken(tokenString string) (Claims, error) {
	opts := []jwt.ParserOption{
		jwt.WithValidMethods([]string{v.algorithm}),
		jwt.WithExpirationRequired(),
		jwt.WithLeeway(30 * time.Second),
	}
	if v.issuer != "" {
		opts = append(opts, jwt.WithIssuer(v.issuer))
	}
	if v.audience != "" {
		opts = append(opts, jwt.WithAudience(v.audience))
	}

	parsed := &rawClaims{}
	token, err := jwt.ParseWithClaims(tokenString, parsed, func(t *jwt.Token) (any, error) {
		if v.algorithm == "RS256" {
			return v.rsaPublicKey, nil
		}
		return v.hmacSecret, nil
	}, opts...)
	if err != nil || !token.Valid {
		return Claims{}, fmt.Errorf("token inválido: %w", err)
	}

	sub := strings.TrimSpace(parsed.Subject)
	if sub == "" {
		return Claims{}, errors.New("falta claim obligatorio 'sub'")
	}
	role := strings.ToLower(strings.TrimSpace(parsed.Role))
	switch role {
	case "cliente", "farmaceutico", "gerente":
	default:
		return Claims{}, errors.New("rol de usuario inválido en el token")
	}

	username := strings.TrimSpace(parsed.Username)
	if username == "" {
		username = sub
	}

	return Claims{
		Sub:        sub,
		Username:   username,
		Role:       role,
		ClienteID:  parsed.ClienteID,
		SucursalID: parsed.SucursalID,
		Issuer:     parsed.Issuer,
		JTI:        parsed.ID,
	}, nil
}

// Middleware protege los endpoints HTTP validando Origin y Bearer JWT.
func (v *Verifier) Middleware(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/health" {
			writeJSON(w, http.StatusOK, map[string]string{
				"status":  "ok",
				"service": "soporte-mcp",
			})
			return
		}

		origin := r.Header.Get("Origin")
		if !IsOriginAllowed(origin, v.allowedOrigins) {
			writeJSON(w, http.StatusForbidden, map[string]string{
				"error": fmt.Sprintf("encabezado Origin no permitido: %s", origin),
			})
			return
		}

		authHeader := r.Header.Get("Authorization")
		if len(authHeader) < 7 || !strings.EqualFold(authHeader[:7], "Bearer ") {
			w.Header().Set("WWW-Authenticate", "Bearer")
			writeJSON(w, http.StatusUnauthorized, map[string]string{
				"error": "falta encabezado Authorization Bearer válido",
			})
			return
		}

		tokenStr := strings.TrimSpace(authHeader[7:])
		if tokenStr == "" {
			w.Header().Set("WWW-Authenticate", "Bearer")
			writeJSON(w, http.StatusUnauthorized, map[string]string{
				"error": "token Bearer vacío",
			})
			return
		}

		claims, err := v.ValidateToken(tokenStr)
		if err != nil {
			w.Header().Set("WWW-Authenticate", `Bearer error="invalid_token"`)
			writeJSON(w, http.StatusUnauthorized, map[string]string{
				"error": err.Error(),
			})
			return
		}

		ctx := ContextWithClaims(r.Context(), claims)
		next.ServeHTTP(w, r.WithContext(ctx))
	})
}

func writeJSON(w http.ResponseWriter, status int, payload any) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(payload)
}
