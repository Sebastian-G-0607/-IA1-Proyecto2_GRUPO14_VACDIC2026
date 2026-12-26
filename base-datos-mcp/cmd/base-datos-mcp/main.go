package main

import (
	"context"
	"encoding/json"
	"errors"
	"log"
	"net"
	"net/http"
	"os"
	"os/signal"
	"strconv"
	"syscall"
	"time"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/Sebastian-G-0607/IA1-Proyecto2-GRUPO14_VACDIC2026/base-datos-mcp/internal/auth"
	"github.com/Sebastian-G-0607/IA1-Proyecto2-GRUPO14_VACDIC2026/base-datos-mcp/internal/config"
	"github.com/Sebastian-G-0607/IA1-Proyecto2-GRUPO14_VACDIC2026/base-datos-mcp/internal/db"
	"github.com/Sebastian-G-0607/IA1-Proyecto2-GRUPO14_VACDIC2026/base-datos-mcp/internal/mcpserver"
)

func main() {
	cfg, err := config.Load()
	if err != nil {
		log.Fatalf("configuración inválida: %v", err)
	}
	var publicKeyPEM []byte
	if cfg.HasDefaultPublicKey() {
		publicKeyPEM, err = cfg.ResolvePublicKey()
		if err != nil {
			log.Fatalf("clave pública JWT: %v", err)
		}
	}
	keysByKID, err := cfg.ResolvePublicKeysByKID()
	if err != nil {
		log.Fatalf("claves públicas JWT por kid: %v", err)
	}
	verifier, err := auth.NewVerifierWithKeys(
		publicKeyPEM,
		keysByKID,
		cfg.JWTIssuers,
		cfg.JWTAudience,
		cfg.JWTLeeway,
		cfg.AllowedOrigins,
		"/health",
	)
	if err != nil {
		log.Fatalf("validador JWT: %v", err)
	}

	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()

	manager, err := db.NewManager(ctx, cfg.DB)
	if err != nil {
		log.Fatalf("base de datos: %v", err)
	}
	defer manager.Close()

	// Un servidor sin explicar_consulta para cliente/farmacéutico y otro con la
	// tool extra para gerente. La selección usa el rol verificado del JWT.
	servidorBase := mcpserver.NuevoServidor(manager, false)
	servidorGerente := mcpserver.NuevoServidor(manager, true)
	getServer := func(r *http.Request) *mcp.Server {
		claims, ok := auth.ClaimsDesdeContexto(r.Context())
		if ok && claims.Role == config.RolGerente {
			return servidorGerente
		}
		return servidorBase
	}

	mcpHandler := mcp.NewStreamableHTTPHandler(getServer, &mcp.StreamableHTTPOptions{
		JSONResponse: cfg.JSONResponse,
		Stateless:    true,
	})

	mux := http.NewServeMux()
	mux.Handle(cfg.MCPPath, mcpHandler)
	mux.HandleFunc("/health", healthHandler(manager))

	addr := net.JoinHostPort(cfg.Host, strconv.Itoa(cfg.Port))
	httpServer := &http.Server{
		Addr:              addr,
		Handler:           verifier.Middleware(mux),
		ReadHeaderTimeout: 10 * time.Second,
		IdleTimeout:       120 * time.Second,
	}

	go func() {
		log.Printf("base-datos-mcp %s escuchando en http://%s%s (JSONResponse=%v)",
			mcpserver.Version, addr, cfg.MCPPath, cfg.JSONResponse)
		if err := httpServer.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
			log.Fatalf("servidor HTTP: %v", err)
		}
	}()
	go func() {
		estado := manager.Salud(ctx)
		for _, role := range config.RolesDevueltos {
			if !estado[role] {
				log.Printf("ADVERTENCIA: aún no hay conexión a PostgreSQL para el rol %s", role)
			}
		}
	}()

	<-ctx.Done()
	shutdownCtx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	if err := httpServer.Shutdown(shutdownCtx); err != nil {
		log.Printf("error cerrando servidor HTTP: %v", err)
	}
}

func healthHandler(manager *db.Manager) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet && r.Method != http.MethodHead {
			w.Header().Set("Allow", "GET, HEAD")
			http.Error(w, "método no permitido", http.StatusMethodNotAllowed)
			return
		}
		ctx, cancel := context.WithTimeout(r.Context(), 3*time.Second)
		defer cancel()
		estado := manager.Salud(ctx)
		ok := true
		for _, role := range config.RolesDevueltos {
			if !estado[role] {
				ok = false
			}
		}
		codigo := http.StatusOK
		salud := "ok"
		if !ok {
			codigo = http.StatusServiceUnavailable
			salud = "degradado"
		}
		w.Header().Set("Content-Type", "application/json; charset=utf-8")
		w.WriteHeader(codigo)
		if r.Method == http.MethodHead {
			return
		}
		_ = json.NewEncoder(w).Encode(map[string]any{
			"estado":     salud,
			"servicio":   "base-datos-mcp",
			"version":    mcpserver.Version,
			"base_datos": estado,
		})
	}
}
