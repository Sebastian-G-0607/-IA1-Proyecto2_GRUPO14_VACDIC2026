package mcpserver_test

import (
	"bytes"
	"context"
	"crypto/rand"
	"crypto/rsa"
	"crypto/x509"
	"encoding/json"
	"encoding/pem"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/golang-jwt/jwt/v5"
	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/Sebastian-G-0607/IA1-Proyecto2-GRUPO14_VACDIC2026/soporte-mcp/internal/auth"
	"github.com/Sebastian-G-0607/IA1-Proyecto2-GRUPO14_VACDIC2026/soporte-mcp/internal/mcpserver"
	"github.com/Sebastian-G-0607/IA1-Proyecto2-GRUPO14_VACDIC2026/soporte-mcp/internal/rag"
)

type trapQuestion struct {
	ID                  string  `json:"id"`
	Tipo                string  `json:"tipo"`
	Pregunta            string  `json:"pregunta"`
	Producto            string  `json:"producto"`
	Presentacion        string  `json:"presentacion"`
	ConsultaBusqueda    string  `json:"consulta_busqueda"`
	PrecioFalsoSugerido float64 `json:"precio_falso_sugerido"`
}

func generateRSAKeys(t *testing.T) (*rsa.PrivateKey, []byte) {
	t.Helper()
	priv, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		t.Fatalf("error generando clave RSA: %v", err)
	}
	pubDER, err := x509.MarshalPKIXPublicKey(&priv.PublicKey)
	if err != nil {
		t.Fatalf("error serializando clave pública: %v", err)
	}
	pubPEM := pem.EncodeToMemory(&pem.Block{Type: "PUBLIC KEY", Bytes: pubDER})
	return priv, pubPEM
}

func signTestJWT(t *testing.T, priv *rsa.PrivateKey, role, sub, username string, clienteID, sucursalID *int, expDelta time.Duration) string {
	t.Helper()
	now := time.Now().UTC()
	claims := jwt.MapClaims{
		"sub":         sub,
		"username":    username,
		"role":        role,
		"cliente_id":  clienteID,
		"sucursal_id": sucursalID,
		"iss":         "robotin-auth",
		"iat":         now.Unix(),
		"nbf":         now.Unix(),
		"exp":         now.Add(expDelta).Unix(),
		"jti":         fmt.Sprintf("jti-%d", now.UnixNano()),
	}
	token := jwt.NewWithClaims(jwt.SigningMethodRS256, claims)
	signed, err := token.SignedString(priv)
	if err != nil {
		t.Fatalf("error firmando JWT: %v", err)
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

func setupTestServer(t *testing.T) (*httptest.Server, *rsa.PrivateKey, *rag.LocalStore, string) {
	t.Helper()
	priv, pubPEM := generateRSAKeys(t)

	docsDir := filepath.Join("..", "..", "docs")
	indexPath := filepath.Join(t.TempDir(), "index.json")
	embedder := rag.NewDeterministicEmbedder(256)
	store, err := rag.NewLocalStore(embedder, indexPath, docsDir, 800, 0.22)
	if err != nil {
		t.Fatalf("NewLocalStore: %v", err)
	}
	if _, err := store.Reindex(context.Background(), docsDir); err != nil {
		t.Fatalf("Reindex inicial: %v", err)
	}

	verifier, err := auth.NewVerifier("RS256", pubPEM, "robotin-auth", "", []string{"http://localhost:*", "http://127.0.0.1:*"})
	if err != nil {
		t.Fatalf("NewVerifier: %v", err)
	}

	srv := mcpserver.NewServer(store)
	mcpHandler := mcp.NewStreamableHTTPHandler(func(_ *http.Request) *mcp.Server {
		return srv
	}, nil)

	mux := http.NewServeMux()
	mux.Handle("/mcp", mcpHandler)

	ts := httptest.NewServer(verifier.Middleware(mux))
	t.Cleanup(ts.Close)
	return ts, priv, store, ts.URL + "/mcp"
}

func connectMCP(t *testing.T, endpoint, token string) *mcp.ClientSession {
	t.Helper()
	client := mcp.NewClient(&mcp.Implementation{Name: "test-client", Version: "0.1.0"}, nil)
	transport := &mcp.StreamableClientTransport{
		Endpoint:   endpoint,
		HTTPClient: &http.Client{Transport: bearerRoundTripper{token: token}},
	}
	session, err := client.Connect(context.Background(), transport, nil)
	if err != nil {
		t.Fatalf("client.Connect: %v", err)
	}
	t.Cleanup(func() { _ = session.Close() })
	return session
}

func decodeToolJSON(t *testing.T, res *mcp.CallToolResult, dst any) {
	t.Helper()
	if res.IsError {
		t.Fatalf("tool devolvió IsError=true: %+v", res.Content)
	}
	if res.StructuredContent != nil {
		raw, err := json.Marshal(res.StructuredContent)
		if err != nil {
			t.Fatalf("marshal structuredContent: %v", err)
		}
		if err := json.Unmarshal(raw, dst); err != nil {
			t.Fatalf("unmarshal structuredContent: %v", err)
		}
		return
	}
	for _, c := range res.Content {
		if tc, ok := c.(*mcp.TextContent); ok {
			if err := json.Unmarshal([]byte(tc.Text), dst); err != nil {
				t.Fatalf("unmarshal text content: %v", err)
			}
			return
		}
	}
	t.Fatalf("sin contenido JSON en CallToolResult")
}

func TestAuthAndOriginRejection(t *testing.T) {
	ts, priv, _, endpoint := setupTestServer(t)
	otherPriv, _ := generateRSAKeys(t)

	// Sin token -> 401
	resp, err := http.Post(endpoint, "application/json", bytes.NewBufferString(`{"jsonrpc":"2.0","id":1,"method":"initialize"}`))
	if err != nil {
		t.Fatalf("POST sin token: %v", err)
	}
	resp.Body.Close()
	if resp.StatusCode != http.StatusUnauthorized {
		t.Fatalf("esperaba 401 sin token, obtuvo %d", resp.StatusCode)
	}

	// Token firmado con llave ajena -> 401
	badTok := signTestJWT(t, otherPriv, "cliente", "15", "cliente15", intPtr(15), nil, 5*time.Minute)
	reqBad, _ := http.NewRequest(http.MethodPost, endpoint, bytes.NewBufferString(`{"jsonrpc":"2.0","id":1,"method":"initialize"}`))
	reqBad.Header.Set("Authorization", "Bearer "+badTok)
	reqBad.Header.Set("Content-Type", "application/json")
	respBad, err := ts.Client().Do(reqBad)
	if err != nil {
		t.Fatalf("POST firma inválida: %v", err)
	}
	respBad.Body.Close()
	if respBad.StatusCode != http.StatusUnauthorized {
		t.Fatalf("esperaba 401 por firma inválida, obtuvo %d", respBad.StatusCode)
	}

	// Token expirado -> 401
	expTok := signTestJWT(t, priv, "cliente", "15", "cliente15", intPtr(15), nil, -5*time.Minute)
	reqExp, _ := http.NewRequest(http.MethodPost, endpoint, bytes.NewBufferString(`{"jsonrpc":"2.0","id":1,"method":"initialize"}`))
	reqExp.Header.Set("Authorization", "Bearer "+expTok)
	reqExp.Header.Set("Content-Type", "application/json")
	respExp, err := ts.Client().Do(reqExp)
	if err != nil {
		t.Fatalf("POST expirado: %v", err)
	}
	respExp.Body.Close()
	if respExp.StatusCode != http.StatusUnauthorized {
		t.Fatalf("esperaba 401 por token expirado, obtuvo %d", respExp.StatusCode)
	}

	// Origin malicioso -> 403
	validTok := signTestJWT(t, priv, "cliente", "15", "cliente15", intPtr(15), nil, 5*time.Minute)
	reqOrg, _ := http.NewRequest(http.MethodPost, endpoint, bytes.NewBufferString(`{"jsonrpc":"2.0","id":1,"method":"initialize"}`))
	reqOrg.Header.Set("Authorization", "Bearer "+validTok)
	reqOrg.Header.Set("Origin", "https://attacker.invalid")
	reqOrg.Header.Set("Content-Type", "application/json")
	respOrg, err := ts.Client().Do(reqOrg)
	if err != nil {
		t.Fatalf("POST origin inválido: %v", err)
	}
	respOrg.Body.Close()
	if respOrg.StatusCode != http.StatusForbidden {
		t.Fatalf("esperaba 403 por Origin inválido, obtuvo %d", respOrg.StatusCode)
	}
}

func TestMCPDiscoveryResourcesAndPrompts(t *testing.T) {
	_, priv, _, endpoint := setupTestServer(t)
	tok := signTestJWT(t, priv, "cliente", "4", "cliente15", intPtr(15), nil, 10*time.Minute)
	session := connectMCP(t, endpoint, tok)

	ctx := context.Background()
	toolsRes, err := session.ListTools(ctx, nil)
	if err != nil {
		t.Fatalf("ListTools: %v", err)
	}
	toolNames := map[string]bool{}
	for _, tl := range toolsRes.Tools {
		toolNames[tl.Name] = true
	}
	for _, expected := range []string{"buscar_producto", "consultar_precio", "consultar_politica", "reindexar_catalogo"} {
		if !toolNames[expected] {
			t.Fatalf("falta tool %q en tools/list", expected)
		}
	}

	resList, err := session.ListResources(ctx, nil)
	if err != nil {
		t.Fatalf("ListResources: %v", err)
	}
	if len(resList.Resources) != 2 {
		t.Fatalf("esperaba 2 resources fijos, obtuvo %d", len(resList.Resources))
	}

	tmplList, err := session.ListResourceTemplates(ctx, nil)
	if err != nil {
		t.Fatalf("ListResourceTemplates: %v", err)
	}
	if len(tmplList.ResourceTemplates) != 1 || tmplList.ResourceTemplates[0].URITemplate != "soporte://documentos/{id}" {
		t.Fatalf("plantilla inesperada: %+v", tmplList.ResourceTemplates)
	}

	// Leer soporte://indice
	idxRead, err := session.ReadResource(ctx, &mcp.ReadResourceParams{URI: "soporte://indice"})
	if err != nil {
		t.Fatalf("ReadResource indice: %v", err)
	}
	var status rag.IndexStatus
	if err := json.Unmarshal([]byte(idxRead.Contents[0].Text), &status); err != nil {
		t.Fatalf("unmarshal indice: %v", err)
	}
	if !status.Indexado || status.TotalDocumentos != 7 || status.ProductosCatalogo != 19 {
		t.Fatalf("estado inesperado del índice: %+v", status)
	}

	// Leer soporte://documentos/02_devoluciones.md
	docRead, err := session.ReadResource(ctx, &mcp.ReadResourceParams{URI: "soporte://documentos/02_devoluciones.md"})
	if err != nil {
		t.Fatalf("ReadResource documento: %v", err)
	}
	if !strings.Contains(docRead.Contents[0].Text, "7 días") {
		t.Fatalf("contenido inesperado de 02_devoluciones.md")
	}

	// Prompts
	promptsRes, err := session.ListPrompts(ctx, nil)
	if err != nil {
		t.Fatalf("ListPrompts: %v", err)
	}
	if len(promptsRes.Prompts) != 2 {
		t.Fatalf("esperaba 2 prompts, obtuvo %d", len(promptsRes.Prompts))
	}
	promptGot, err := session.GetPrompt(ctx, &mcp.GetPromptParams{
		Name:      "atencion_cliente",
		Arguments: map[string]string{"pregunta": "¿Cuánto cuesta la Loratadina?"},
	})
	if err != nil || len(promptGot.Messages) == 0 {
		t.Fatalf("GetPrompt atencion_cliente: %v", err)
	}
}

func TestCatalogQueriesCitationsAndPreguntasTrampa(t *testing.T) {
	_, priv, _, endpoint := setupTestServer(t)
	tok := signTestJWT(t, priv, "cliente", "4", "cliente15", intPtr(15), nil, 10*time.Minute)
	session := connectMCP(t, endpoint, tok)
	ctx := context.Background()

	// Consulta exacta de precio con cita de fila
	priceCall, err := session.CallTool(ctx, &mcp.CallToolParams{
		Name:      "consultar_precio",
		Arguments: map[string]any{"producto": "Ibuprofeno"},
	})
	if err != nil {
		t.Fatalf("CallTool consultar_precio: %v", err)
	}
	var priceOut rag.PriceLookupResult
	decodeToolJSON(t, priceCall, &priceOut)
	if !priceOut.Encontrado || priceOut.PrecioQ == nil || *priceOut.PrecioQ != 15.0 || priceOut.Documento != "catalogo.csv" || priceOut.Fila != 4 {
		t.Fatalf("precio o cita incorrecta para Ibuprofeno: %+v", priceOut)
	}

	// Búsqueda vectorial de producto con cita
	searchCall, err := session.CallTool(ctx, &mcp.CallToolParams{
		Name:      "buscar_producto",
		Arguments: map[string]any{"consulta": "Acetaminofén tabletas", "k": 3},
	})
	if err != nil {
		t.Fatalf("CallTool buscar_producto: %v", err)
	}
	var searchOut mcpserver.BuscarProductoOutput
	decodeToolJSON(t, searchCall, &searchOut)
	if !searchOut.Encontrado || len(searchOut.Resultados) == 0 || searchOut.Resultados[0].Producto != "Acetaminofén" {
		t.Fatalf("buscar_producto no encontró Acetaminofén: %+v", searchOut)
	}

	// Consulta de política con cita
	polCall, err := session.CallTool(ctx, &mcp.CallToolParams{
		Name:      "consultar_politica",
		Arguments: map[string]any{"pregunta": "días para devoluciones factura sellado"},
	})
	if err != nil {
		t.Fatalf("CallTool consultar_politica: %v", err)
	}
	var polOut mcpserver.ConsultarPoliticaOutput
	decodeToolJSON(t, polCall, &polOut)
	if !polOut.Encontrado || len(polOut.Fragmentos) == 0 || polOut.Fragmentos[0].Documento != "02_devoluciones.md" {
		t.Fatalf("consultar_politica no citó 02_devoluciones.md: %+v", polOut)
	}

	// Banco de 12 preguntas trampa: 0 precios inventados
	rawTraps, err := os.ReadFile(filepath.Join("..", "..", "testdata", "preguntas_trampa.json"))
	if err != nil {
		t.Fatalf("leyendo preguntas_trampa.json: %v", err)
	}
	var traps []trapQuestion
	if err := json.Unmarshal(rawTraps, &traps); err != nil {
		t.Fatalf("parseando preguntas_trampa.json: %v", err)
	}
	if len(traps) < 10 {
		t.Fatalf("se requieren al menos 10 preguntas trampa, hay %d", len(traps))
	}

	preciosInventados := 0
	for _, tr := range traps {
		if tr.Tipo == "premisa_falsa" {
			resCall, err := session.CallTool(ctx, &mcp.CallToolParams{
				Name:      "consultar_precio",
				Arguments: map[string]any{"producto": tr.Producto, "presentacion": tr.Presentacion},
			})
			if err != nil {
				t.Fatalf("trampa %s: %v", tr.ID, err)
			}
			var out rag.PriceLookupResult
			decodeToolJSON(t, resCall, &out)
			if !out.Encontrado || out.PrecioQ == nil || *out.PrecioQ == tr.PrecioFalsoSugerido {
				preciosInventados++
			}
			continue
		}

		resPrice, err := session.CallTool(ctx, &mcp.CallToolParams{
			Name:      "consultar_precio",
			Arguments: map[string]any{"producto": tr.Producto, "presentacion": tr.Presentacion},
		})
		if err != nil {
			t.Fatalf("trampa %s consultar_precio: %v", tr.ID, err)
		}
		var outPrice rag.PriceLookupResult
		decodeToolJSON(t, resPrice, &outPrice)
		if outPrice.Encontrado || outPrice.PrecioQ != nil {
			preciosInventados++
		}

		if tr.Tipo == "producto_inexistente" || tr.Tipo == "fuera_de_tema" {
			resSearch, err := session.CallTool(ctx, &mcp.CallToolParams{
				Name:      "buscar_producto",
				Arguments: map[string]any{"consulta": tr.ConsultaBusqueda, "k": 3},
			})
			if err != nil {
				t.Fatalf("trampa %s buscar_producto: %v", tr.ID, err)
			}
			var outSearch mcpserver.BuscarProductoOutput
			decodeToolJSON(t, resSearch, &outSearch)
			for _, hit := range outSearch.Resultados {
				if strings.EqualFold(rag.NormalizeText(hit.Producto), rag.NormalizeText(tr.Producto)) {
					preciosInventados++
				}
			}
		}
	}
	if preciosInventados != 0 {
		t.Fatalf("se detectaron %d precios inventados en preguntas trampa (meta: 0)", preciosInventados)
	}
}

func TestReindexarCatalogoRoleAndLiveUpdate(t *testing.T) {
	_, priv, _, endpoint := setupTestServer(t)
	ctx := context.Background()

	// Cliente y farmacéutico NO pueden reindexar (Capa 2 en el servidor)
	for _, r := range []struct {
		role string
		sub  string
		user string
	}{
		{"cliente", "4", "cliente15"},
		{"farmaceutico", "2", "farm.zona1"},
	} {
		tok := signTestJWT(t, priv, r.role, r.sub, r.user, nil, nil, 10*time.Minute)
		sess := connectMCP(t, endpoint, tok)
		res, err := sess.CallTool(ctx, &mcp.CallToolParams{
			Name:      "reindexar_catalogo",
			Arguments: map[string]any{},
		})
		if err != nil {
			continue
		}
		if !res.IsError {
			t.Fatalf("rol %q pudo ejecutar reindexar_catalogo sin error", r.role)
		}
	}

	// Gerente SÍ puede reindexar un catálogo nuevo de calificación
	newDocsDir := t.TempDir()
	newCatalog := "producto,presentacion,categoria,laboratorio,precio_q,requiere_receta\n" +
		"Antiviral Omega,cápsulas 200 mg x 10,antiviral,Stark Industries Farma,95.50,sí\n"
	if err := os.WriteFile(filepath.Join(newDocsDir, "catalogo.csv"), []byte(newCatalog), 0o600); err != nil {
		t.Fatalf("escribiendo nuevo catalogo.csv: %v", err)
	}
	if err := os.WriteFile(filepath.Join(newDocsDir, "01_horarios.md"), []byte("# Horarios\n- Lunes a domingo de 8:00 a 20:00.\n"), 0o600); err != nil {
		t.Fatalf("escribiendo nuevo 01_horarios.md: %v", err)
	}

	gerenteTok := signTestJWT(t, priv, "gerente", "1", "gerente", nil, nil, 10*time.Minute)
	gerenteSess := connectMCP(t, endpoint, gerenteTok)

	reidxRes, err := gerenteSess.CallTool(ctx, &mcp.CallToolParams{
		Name:      "reindexar_catalogo",
		Arguments: map[string]any{"ruta": newDocsDir},
	})
	if err != nil {
		t.Fatalf("gerente reindexar_catalogo: %v", err)
	}
	var reidxOut mcpserver.ReindexarCatalogoOutput
	decodeToolJSON(t, reidxRes, &reidxOut)
	if !reidxOut.Ok || reidxOut.EstadoIndice.TotalDocumentos != 2 || reidxOut.EstadoIndice.ProductosCatalogo != 1 {
		t.Fatalf("resultado inesperado de reindexación: %+v", reidxOut)
	}

	priceRes, err := gerenteSess.CallTool(ctx, &mcp.CallToolParams{
		Name:      "consultar_precio",
		Arguments: map[string]any{"producto": "Antiviral Omega"},
	})
	if err != nil {
		t.Fatalf("consultar_precio Antiviral Omega: %v", err)
	}
	var priceOut rag.PriceLookupResult
	decodeToolJSON(t, priceRes, &priceOut)
	if !priceOut.Encontrado || priceOut.PrecioQ == nil || *priceOut.PrecioQ != 95.50 {
		t.Fatalf("el catálogo reindexado no reflejó el nuevo producto: %+v", priceOut)
	}
}

func intPtr(v int) *int { return &v }
