// Package auth valida los JWT RS256 emitidos por Robotín y los tokens de
// servicio de las tarjetas, y propaga la identidad verificada por solicitud.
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

// Claims es la identidad ya verificada que se toma del JWT, nunca de los
// argumentos de una herramienta MCP.
type Claims struct {
	Sub        string
	Username   string
	Role       string
	ClienteID  *int
	SucursalID *int
	Issuer     string
	JTI        string
}

type contextKey string

const claimsContextKey contextKey = "base_datos_mcp_claims"

// ConClaims guarda los claims verificados en el contexto de la petición.
func ConClaims(ctx context.Context, claims Claims) context.Context {
	return context.WithValue(ctx, claimsContextKey, claims)
}

// ClaimsDesdeContexto obtiene los claims verificados de la petición.
func ClaimsDesdeContexto(ctx context.Context) (Claims, bool) {
	claims, ok := ctx.Value(claimsContextKey).(Claims)
	return claims, ok
}

// Verifier valida firma RS256, vigencia, emisor opcional y Origin.
type Verifier struct {
	publicKey       *rsa.PublicKey
	publicKeysByKID map[string]*rsa.PublicKey
	issuers         []string
	audience        string
	leeway          time.Duration
	allowedOrigins  []string
	healthPath      string
}

type rawClaims struct {
	Username   string `json:"username"`
	Role       string `json:"role"`
	ClienteID  *int   `json:"cliente_id"`
	SucursalID *int   `json:"sucursal_id"`
	jwt.RegisteredClaims
}

// NewVerifier construye un validador RS256 con una clave pública PEM.
func NewVerifier(
	publicKeyPEM []byte,
	issuers []string,
	audience string,
	leeway time.Duration,
	allowedOrigins []string,
	healthPath string,
) (*Verifier, error) {
	return NewVerifierWithKeys(publicKeyPEM, nil, issuers, audience, leeway, allowedOrigins, healthPath)
}

// NewVerifierWithKeys construye un validador RS256 con una clave pública por
// defecto opcional y un mapa de claves públicas indexadas por kid.
func NewVerifierWithKeys(
	defaultPublicKeyPEM []byte,
	publicKeysByKID map[string][]byte,
	issuers []string,
	audience string,
	leeway time.Duration,
	allowedOrigins []string,
	healthPath string,
) (*Verifier, error) {
	var defaultKey *rsa.PublicKey
	if len(defaultPublicKeyPEM) > 0 {
		parsed, err := jwt.ParseRSAPublicKeyFromPEM(defaultPublicKeyPEM)
		if err != nil {
			return nil, fmt.Errorf("clave pública RSA inválida: %w", err)
		}
		defaultKey = parsed
	}

	parsedByKID := make(map[string]*rsa.PublicKey, len(publicKeysByKID))
	for rawKID, pemBytes := range publicKeysByKID {
		kid := strings.TrimSpace(rawKID)
		if kid == "" {
			continue
		}
		if len(pemBytes) == 0 {
			return nil, fmt.Errorf("clave pública JWT vacía para kid %q", kid)
		}
		parsed, err := jwt.ParseRSAPublicKeyFromPEM(pemBytes)
		if err != nil {
			return nil, fmt.Errorf("clave pública RSA inválida para kid %q: %w", kid, err)
		}
		parsedByKID[kid] = parsed
	}

	if defaultKey == nil && len(parsedByKID) == 0 {
		return nil, errors.New("clave pública JWT vacía")
	}

	if allowedOrigins == nil {
		allowedOrigins = []string{"http://localhost:*", "http://127.0.0.1:*", "http://[::1]:*"}
	}
	if healthPath == "" {
		healthPath = "/health"
	}
	return &Verifier{
		publicKey:       defaultKey,
		publicKeysByKID: parsedByKID,
		issuers:         issuers,
		audience:        strings.TrimSpace(audience),
		leeway:          leeway,
		allowedOrigins:  allowedOrigins,
		healthPath:      healthPath,
	}, nil
}

// ValidarToken valida firma, expiración y claims obligatorios.
func (v *Verifier) ValidarToken(tokenString string) (Claims, error) {
	opciones := []jwt.ParserOption{
		jwt.WithValidMethods([]string{jwt.SigningMethodRS256.Alg()}),
		jwt.WithExpirationRequired(),
		jwt.WithIssuedAt(),
		jwt.WithLeeway(v.leeway),
	}
	if v.audience != "" {
		opciones = append(opciones, jwt.WithAudience(v.audience))
	}

	raw := &rawClaims{}
	token, err := jwt.ParseWithClaims(tokenString, raw, func(t *jwt.Token) (any, error) {
		if t.Method != jwt.SigningMethodRS256 {
			return nil, fmt.Errorf("algoritmo de firma no permitido: %s", t.Method.Alg())
		}
		if kidRaw, ok := t.Header["kid"]; ok {
			if kid, ok := kidRaw.(string); ok {
				if trimmed := strings.TrimSpace(kid); trimmed != "" {
					if pub, exists := v.publicKeysByKID[trimmed]; exists {
						return pub, nil
					}
				}
			}
		}
		if v.publicKey != nil {
			return v.publicKey, nil
		}
		return nil, fmt.Errorf("no hay clave pública RSA configurada para kid %q", t.Header["kid"])
	}, opciones...)
	if err != nil || token == nil || !token.Valid {
		return Claims{}, fmt.Errorf("token JWT inválido: %w", err)
	}

	if len(v.issuers) > 0 {
		issuer := strings.TrimSpace(raw.Issuer)
		if issuer == "" || !contains(v.issuers, issuer) {
			return Claims{}, errors.New("el emisor (iss) del token JWT no está permitido")
		}
	}

	sub := strings.TrimSpace(raw.Subject)
	if sub == "" {
		return Claims{}, errors.New("falta el claim obligatorio 'sub'")
	}
	role := strings.ToLower(strings.TrimSpace(raw.Role))
	switch role {
	case "cliente", "farmaceutico", "gerente":
	default:
		return Claims{}, errors.New("el rol del token JWT no es válido")
	}

	username := strings.TrimSpace(raw.Username)
	if username == "" {
		username = sub
	}

	return Claims{
		Sub:        sub,
		Username:   username,
		Role:       role,
		ClienteID:  raw.ClienteID,
		SucursalID: raw.SucursalID,
		Issuer:     raw.Issuer,
		JTI:        raw.ID,
	}, nil
}

func contains(items []string, value string) bool {
	for _, item := range items {
		if item == value {
			return true
		}
	}
	return false
}

// IsOriginAllowed acepta ausencia de Origin (clientes que no son navegadores)
// y valida el valor cuando la petición sí lo trae.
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

// Middleware valida Origin, exige Bearer JWT y publica los claims en el contexto.
func (v *Verifier) Middleware(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == v.healthPath {
			next.ServeHTTP(w, r)
			return
		}

		origin := r.Header.Get("Origin")
		if !IsOriginAllowed(origin, v.allowedOrigins) {
			writeJSON(w, http.StatusForbidden, map[string]string{
				"error": "encabezado Origin no permitido",
			})
			return
		}

		authHeader := strings.TrimSpace(r.Header.Get("Authorization"))
		if len(authHeader) < 7 || !strings.EqualFold(authHeader[:7], "Bearer ") {
			w.Header().Set("WWW-Authenticate", "Bearer")
			writeJSON(w, http.StatusUnauthorized, map[string]string{
				"error": "falta el encabezado Authorization: Bearer <token>",
			})
			return
		}
		tokenString := strings.TrimSpace(authHeader[7:])
		if tokenString == "" {
			w.Header().Set("WWW-Authenticate", "Bearer")
			writeJSON(w, http.StatusUnauthorized, map[string]string{
				"error": "token Bearer vacío",
			})
			return
		}

		claims, err := v.ValidarToken(tokenString)
		if err != nil {
			w.Header().Set("WWW-Authenticate", `Bearer error="invalid_token"`)
			writeJSON(w, http.StatusUnauthorized, map[string]string{
				"error": err.Error(),
			})
			return
		}

		ctx := ConClaims(r.Context(), claims)
		next.ServeHTTP(w, r.WithContext(ctx))
	})
}

func writeJSON(w http.ResponseWriter, status int, payload any) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(payload)
}
