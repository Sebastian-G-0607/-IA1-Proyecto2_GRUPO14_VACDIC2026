package auth

import (
	"crypto/rand"
	"crypto/rsa"
	"crypto/x509"
	"encoding/pem"
	"fmt"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/golang-jwt/jwt/v5"
)

func generarClaves(t *testing.T) (*rsa.PrivateKey, []byte) {
	t.Helper()
	priv, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		t.Fatalf("generar clave: %v", err)
	}
	der, err := x509.MarshalPKIXPublicKey(&priv.PublicKey)
	if err != nil {
		t.Fatalf("serializar pública: %v", err)
	}
	pub := pem.EncodeToMemory(&pem.Block{Type: "PUBLIC KEY", Bytes: der})
	return priv, pub
}

func firmar(t *testing.T, priv *rsa.PrivateKey, claims jwt.MapClaims) string {
	t.Helper()
	token := jwt.NewWithClaims(jwt.SigningMethodRS256, claims)
	signed, err := token.SignedString(priv)
	if err != nil {
		t.Fatalf("firmar token: %v", err)
	}
	return signed
}

func claimsValidos(role, sub string) jwt.MapClaims {
	now := time.Now().UTC()
	return jwt.MapClaims{
		"sub":      sub,
		"username": "usuario-" + sub,
		"role":     role,
		"iss":      "robotin-mcp-client",
		"iat":      now.Unix(),
		"nbf":      now.Unix(),
		"exp":      now.Add(5 * time.Minute).Unix(),
		"jti":      fmt.Sprintf("jti-%d", now.UnixNano()),
	}
}

func nuevoVerificador(t *testing.T, pub []byte) *Verifier {
	t.Helper()
	v, err := NewVerifier(
		pub,
		[]string{"robotin-mcp-client", "robotin-auth"},
		"",
		30*time.Second,
		[]string{"http://localhost:*", "http://127.0.0.1:*"},
		"/health",
	)
	if err != nil {
		t.Fatalf("NewVerifier: %v", err)
	}
	return v
}

func TestValidarTokenRS256(t *testing.T) {
	priv, pub := generarClaves(t)
	v := nuevoVerificador(t, pub)
	claims := claimsValidos("cliente", "42")
	claims["cliente_id"] = 7
	token := firmar(t, priv, claims)

	got, err := v.ValidarToken(token)
	if err != nil {
		t.Fatalf("token válido rechazado: %v", err)
	}
	if got.Role != "cliente" || got.Sub != "42" || got.Username != "usuario-42" {
		t.Fatalf("claims inesperados: %+v", got)
	}
	if got.ClienteID == nil || *got.ClienteID != 7 {
		t.Fatalf("cliente_id inesperado: %+v", got.ClienteID)
	}
}

func TestValidarTokenRechazaFirmaYOpciones(t *testing.T) {
	priv, pub := generarClaves(t)
	otraPriv, _ := generarClaves(t)
	v := nuevoVerificador(t, pub)

	if _, err := v.ValidarToken(firmar(t, otraPriv, claimsValidos("gerente", "1"))); err == nil {
		t.Fatal("aceptó un token firmado con otra clave")
	}

	expirado := claimsValidos("cliente", "1")
	expirado["exp"] = time.Now().Add(-time.Hour).Unix()
	if _, err := v.ValidarToken(firmar(t, priv, expirado)); err == nil {
		t.Fatal("aceptó un token expirado")
	}

	sinRole := claimsValidos("gerente", "1")
	delete(sinRole, "role")
	if _, err := v.ValidarToken(firmar(t, priv, sinRole)); err == nil {
		t.Fatal("aceptó un token sin rol")
	}

	roleInvalido := claimsValidos("admin", "1")
	if _, err := v.ValidarToken(firmar(t, priv, roleInvalido)); err == nil {
		t.Fatal("aceptó un rol no permitido")
	}

	emisorInvalido := claimsValidos("cliente", "1")
	emisorInvalido["iss"] = "otro-emisor"
	if _, err := v.ValidarToken(firmar(t, priv, emisorInvalido)); err == nil {
		t.Fatal("aceptó un emisor no permitido")
	}

	hs := jwt.NewWithClaims(jwt.SigningMethodHS256, claimsValidos("cliente", "1"))
	hsToken, err := hs.SignedString([]byte("secreto"))
	if err != nil {
		t.Fatalf("firmar HS256: %v", err)
	}
	if _, err := v.ValidarToken(hsToken); err == nil {
		t.Fatal("aceptó un token HS256")
	}
}

func TestMiddleware(t *testing.T) {
	priv, pub := generarClaves(t)
	v := nuevoVerificador(t, pub)
	handler := v.Middleware(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/health" {
			_, _ = w.Write([]byte("ok"))
			return
		}
		claims, ok := ClaimsDesdeContexto(r.Context())
		if !ok {
			http.Error(w, "sin claims", http.StatusInternalServerError)
			return
		}
		_, _ = w.Write([]byte(claims.Role))
	}))

	do := func(path, token, origin string) *httptest.ResponseRecorder {
		req := httptest.NewRequest(http.MethodPost, path, nil)
		if token != "" {
			req.Header.Set("Authorization", "Bearer "+token)
		}
		if origin != "" {
			req.Header.Set("Origin", origin)
		}
		rec := httptest.NewRecorder()
		handler.ServeHTTP(rec, req)
		return rec
	}

	token := firmar(t, priv, claimsValidos("farmaceutico", "3"))
	if rec := do("/mcp", "", ""); rec.Code != http.StatusUnauthorized {
		t.Fatalf("sin token: código %d", rec.Code)
	}
	if rec := do("/mcp", "no.es.jwt", ""); rec.Code != http.StatusUnauthorized {
		t.Fatalf("token inválido: código %d", rec.Code)
	}
	if rec := do("/mcp", token, "https://attacker.invalid"); rec.Code != http.StatusForbidden {
		t.Fatalf("origin inválido: código %d", rec.Code)
	}
	if rec := do("/mcp", token, "http://localhost:6274"); rec.Code != http.StatusOK {
		t.Fatalf("origin permitido: código %d", rec.Code)
	}
	if rec := do("/mcp", token, ""); rec.Code != http.StatusOK || rec.Body.String() != "farmaceutico" {
		t.Fatalf("token válido: código %d, body %q", rec.Code, rec.Body.String())
	}
	if rec := do("/health", "", ""); rec.Code != http.StatusOK {
		t.Fatalf("health sin token: código %d", rec.Code)
	}
	if rec := do("/health", "", "https://attacker.invalid"); rec.Code != http.StatusOK {
		t.Fatalf("health no debe validar Origin: código %d", rec.Code)
	}
}
