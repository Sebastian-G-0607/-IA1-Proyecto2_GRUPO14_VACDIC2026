package main

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"log"
	"net/http"
	"os"
	"os/signal"
	"syscall"
	"time"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/Sebastian-G-0607/IA1-Proyecto2-GRUPO14_VACDIC2026/soporte-mcp/internal/auth"
	"github.com/Sebastian-G-0607/IA1-Proyecto2-GRUPO14_VACDIC2026/soporte-mcp/internal/config"
	"github.com/Sebastian-G-0607/IA1-Proyecto2-GRUPO14_VACDIC2026/soporte-mcp/internal/mcpserver"
	"github.com/Sebastian-G-0607/IA1-Proyecto2-GRUPO14_VACDIC2026/soporte-mcp/internal/rag"
)

func main() {
	cfg := config.LoadFromEnv()
	embedder := rag.NewOllamaEmbedder(cfg.OllamaURL, cfg.OllamaEmbedModel)
	store, err := rag.NewLocalStore(embedder, cfg.IndexPath, cfg.DocsDir, cfg.RAGChunkSize, cfg.RAGMinScore)
	if err != nil {
		log.Fatalf("error inicializando almacén RAG: %v", err)
	}

	if len(os.Args) > 1 && os.Args[1] == "reindex" {
		fs := flag.NewFlagSet("reindex", flag.ExitOnError)
		dirFlag := fs.String("dir", cfg.DocsDir, "directorio con catálogo y políticas a indexar")
		_ = fs.Parse(os.Args[2:])

		ctx, cancel := context.WithTimeout(context.Background(), 2*time.Minute)
		defer cancel()
		status, err := store.Reindex(ctx, *dirFlag)
		if err != nil {
			log.Fatalf("error reindexando %s: %v", *dirFlag, err)
		}
		log.Printf("Reindexación completa: %d documentos, %d fragmentos (%d productos) desde %s",
			status.TotalDocumentos, status.TotalFragmentos, status.ProductosCatalogo, status.RutaDocumentos)
		return
	}

	if len(os.Args) > 1 && os.Args[1] != "serve" {
		log.Fatalf("subcomando no reconocido %q (use 'serve' o 'reindex --dir <ruta>')", os.Args[1])
	}

	keyBytes, err := cfg.ResolveVerificationKey()
	if err != nil {
		log.Fatalf("error de configuración JWT: %v", err)
	}
	verifier, err := auth.NewVerifier(cfg.JWTAlgorithm, keyBytes, cfg.JWTIssuer, cfg.JWTAudience, cfg.AllowedOrigins)
	if err != nil {
		log.Fatalf("error inicializando validador JWT: %v", err)
	}

	// Si no existe índice previo, intenta indexar automáticamente (reintentando brevemente si Ollama arranca en paralelo)
	if !store.Status().Indexado {
		ctx, cancel := context.WithTimeout(context.Background(), 90*time.Second)
		if err := ensureInitialIndex(ctx, store, cfg.DocsDir); err != nil {
			log.Printf("ADVERTENCIA: no se pudo construir índice inicial (%v); ejecute `reindex` o `reindexar_catalogo` cuando Ollama esté listo.", err)
		}
		cancel()
	}

	server := mcpserver.NewServer(store)
	mcpHandler := mcp.NewStreamableHTTPHandler(func(_ *http.Request) *mcp.Server {
		return server
	}, nil)

	mux := http.NewServeMux()
	mux.Handle(cfg.MCPPath, mcpHandler)
	mux.HandleFunc("/health", func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusOK)
	})

	addr := fmt.Sprintf("%s:%d", cfg.Host, cfg.Port)
	httpServer := &http.Server{
		Addr:              addr,
		Handler:           verifier.Middleware(mux),
		ReadHeaderTimeout: 10 * time.Second,
	}

	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()

	go func() {
		log.Printf("soporte-mcp escuchando en http://%s%s (Ollama: %s, modelo: %s)",
			addr, cfg.MCPPath, cfg.OllamaURL, cfg.OllamaEmbedModel)
		if err := httpServer.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
			log.Fatalf("error en servidor HTTP: %v", err)
		}
	}()

	<-ctx.Done()
	shutdownCtx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	if err := httpServer.Shutdown(shutdownCtx); err != nil {
		log.Printf("error cerrando servidor HTTP: %v", err)
	}
}

func ensureInitialIndex(ctx context.Context, store *rag.LocalStore, docsDir string) error {
	var lastErr error
	for attempt := 1; attempt <= 6; attempt++ {
		status, err := store.Reindex(ctx, docsDir)
		if err == nil {
			log.Printf("Índice inicial listo: %d documentos, %d fragmentos.", status.TotalDocumentos, status.TotalFragmentos)
			return nil
		}
		lastErr = err
		select {
		case <-ctx.Done():
			return lastErr
		case <-time.After(3 * time.Second):
		}
	}
	return lastErr
}
