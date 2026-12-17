package rag

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"sync"
	"time"
)

// IndexSnapshot contiene el índice completo persistido en archivo local.
type IndexSnapshot struct {
	UltimaIndexacion string           `json:"ultima_indexacion"`
	ModeloEmbeddings string           `json:"modelo_embeddings"`
	TamanoFragmento  int              `json:"tamano_fragmento"`
	UmbralSimilitud  float64          `json:"umbral_similitud"`
	RutaDocumentos   string           `json:"ruta_documentos"`
	Documentos       []DocumentRecord `json:"documentos"`
	Fragmentos       []Chunk          `json:"fragmentos"`
}

// ProductSearchHit representa un producto recuperado con su cita de fuente y similitud.
type ProductSearchHit struct {
	Producto       string  `json:"producto"`
	Presentacion   string  `json:"presentacion"`
	Categoria      string  `json:"categoria"`
	Laboratorio    string  `json:"laboratorio"`
	PrecioQ        float64 `json:"precio_q"`
	RequiereReceta bool    `json:"requiere_receta"`
	Documento      string  `json:"documento"`
	Fila           int     `json:"fila"`
	Fuente         string  `json:"fuente"`
	Similitud      float64 `json:"similitud"`
}

// PriceLookupResult representa la búsqueda exacta de precio en el catálogo.
type PriceLookupResult struct {
	Encontrado                 bool     `json:"encontrado"`
	Producto                   string   `json:"producto,omitempty"`
	Presentacion               string   `json:"presentacion,omitempty"`
	PrecioQ                    *float64 `json:"precio_q,omitempty"`
	RequiereReceta             *bool    `json:"requiere_receta,omitempty"`
	Documento                  string   `json:"documento,omitempty"`
	Fila                       int      `json:"fila,omitempty"`
	Fuente                     string   `json:"fuente,omitempty"`
	PresentacionesDisponibles  []string `json:"presentaciones_disponibles,omitempty"`
	Mensaje                    string   `json:"mensaje"`
}

// PolicyHit representa un fragmento de política recuperado con cita exacta.
type PolicyHit struct {
	Documento string  `json:"documento"`
	Seccion   string  `json:"seccion"`
	Lineas    string  `json:"lineas"`
	Fuente    string  `json:"fuente"`
	Contenido string  `json:"contenido"`
	Similitud float64 `json:"similitud"`
}

// IndexStatus describe el estado actual del índice para soporte://indice.
type IndexStatus struct {
	Indexado          bool    `json:"indexado"`
	UltimaIndexacion  string  `json:"ultima_indexacion"`
	TotalDocumentos   int     `json:"total_documentos"`
	TotalFragmentos   int     `json:"total_fragmentos"`
	ProductosCatalogo int     `json:"productos_catalogo"`
	ModeloEmbeddings  string  `json:"modelo_embeddings"`
	TamanoFragmento   int     `json:"tamano_fragmento"`
	UmbralSimilitud   float64 `json:"umbral_similitud"`
	RutaDocumentos    string  `json:"ruta_documentos"`
}

// LocalStore gestiona el índice vectorial persistente en disco y sus consultas RAG.
type LocalStore struct {
	mu          sync.RWMutex
	embedder    Embedder
	indexPath   string
	defaultDocs string
	chunkSize   int
	minScore    float64
	snapshot    IndexSnapshot
}

// NewLocalStore inicializa el almacén local cargando el índice existente si existe.
func NewLocalStore(embedder Embedder, indexPath, defaultDocsDir string, chunkSize int, minScore float64) (*LocalStore, error) {
	store := &LocalStore{
		embedder:    embedder,
		indexPath:   indexPath,
		defaultDocs: defaultDocsDir,
		chunkSize:   chunkSize,
		minScore:    minScore,
		snapshot: IndexSnapshot{
			ModeloEmbeddings: embedder.ModelName(),
			TamanoFragmento:  chunkSize,
			UmbralSimilitud:  minScore,
			RutaDocumentos:   defaultDocsDir,
		},
	}

	raw, err := os.ReadFile(indexPath)
	if err == nil {
		var snap IndexSnapshot
		if jsonErr := json.Unmarshal(raw, &snap); jsonErr == nil {
			snap.UmbralSimilitud = minScore
			store.snapshot = snap
		}
	} else if !errors.Is(err, os.ErrNotExist) {
		return nil, err
	}
	return store, nil
}

// Reindex reconstruye el índice vectorial desde ruta (o defaultDocs si está vacía) y lo persiste en disco.
func (s *LocalStore) Reindex(ctx context.Context, docsDir string) (IndexStatus, error) {
	targetDir := strings.TrimSpace(docsDir)
	if targetDir == "" {
		targetDir = s.defaultDocs
	}
	targetDir = filepath.Clean(targetDir)

	docs, chunks, err := ParseDirectory(targetDir, s.chunkSize)
	if err != nil {
		return IndexStatus{}, err
	}

	texts := make([]string, len(chunks))
	for i := range chunks {
		texts[i] = chunks[i].Text
	}

	const batchSize = 32
	for start := 0; start < len(texts); start += batchSize {
		end := start + batchSize
		if end > len(texts) {
			end = len(texts)
		}
		vecs, err := s.embedder.EmbedBatch(ctx, texts[start:end])
		if err != nil {
			return IndexStatus{}, err
		}
		for i := range vecs {
			chunks[start+i].Vector = vecs[i]
		}
	}

	snap := IndexSnapshot{
		UltimaIndexacion: time.Now().UTC().Format(time.RFC3339),
		ModeloEmbeddings: s.embedder.ModelName(),
		TamanoFragmento:  s.chunkSize,
		UmbralSimilitud:  s.minScore,
		RutaDocumentos:   targetDir,
		Documentos:       docs,
		Fragmentos:       chunks,
	}

	if err := s.persistSnapshot(snap); err != nil {
		return IndexStatus{}, err
	}

	s.mu.Lock()
	s.snapshot = snap
	s.mu.Unlock()

	return s.Status(), nil
}

func (s *LocalStore) persistSnapshot(snap IndexSnapshot) error {
	dir := filepath.Dir(s.indexPath)
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return err
	}
	data, err := json.MarshalIndent(snap, "", "  ")
	if err != nil {
		return err
	}
	tmpPath := s.indexPath + ".tmp"
	if err := os.WriteFile(tmpPath, data, 0o600); err != nil {
		return err
	}
	return os.Rename(tmpPath, s.indexPath)
}

// Status devuelve los metadatos actuales del índice.
func (s *LocalStore) Status() IndexStatus {
	s.mu.RLock()
	defer s.mu.RUnlock()

	prodCount := 0
	for _, ch := range s.snapshot.Fragmentos {
		if ch.Kind == "producto" {
			prodCount++
		}
	}
	return IndexStatus{
		Indexado:          len(s.snapshot.Fragmentos) > 0,
		UltimaIndexacion:  s.snapshot.UltimaIndexacion,
		TotalDocumentos:   len(s.snapshot.Documentos),
		TotalFragmentos:   len(s.snapshot.Fragmentos),
		ProductosCatalogo: prodCount,
		ModeloEmbeddings:  s.snapshot.ModeloEmbeddings,
		TamanoFragmento:   s.snapshot.TamanoFragmento,
		UmbralSimilitud:   s.snapshot.UmbralSimilitud,
		RutaDocumentos:    s.snapshot.RutaDocumentos,
	}
}

// ListDocuments devuelve los documentos indexados sin exponer vectores.
func (s *LocalStore) ListDocuments() []DocumentRecord {
	s.mu.RLock()
	defer s.mu.RUnlock()

	out := make([]DocumentRecord, len(s.snapshot.Documentos))
	for i, d := range s.snapshot.Documentos {
		d.Contenido = ""
		out[i] = d
	}
	return out
}

// GetDocument devuelve el documento completo por su identificador.
func (s *LocalStore) GetDocument(id string) (DocumentRecord, bool) {
	s.mu.RLock()
	defer s.mu.RUnlock()

	for _, d := range s.snapshot.Documentos {
		if d.ID == id {
			return d, true
		}
	}
	return DocumentRecord{}, false
}

// BuscarProducto recupera hasta k productos que superan el umbral de similitud.
func (s *LocalStore) BuscarProducto(ctx context.Context, consulta string, k int) ([]ProductSearchHit, bool, error) {
	if strings.TrimSpace(consulta) == "" {
		return nil, false, fmt.Errorf("la consulta de producto no puede estar vacía")
	}
	if k <= 0 {
		k = 5
	}
	if k > 20 {
		k = 20
	}

	s.mu.RLock()
	chunks := make([]Chunk, 0)
	for _, ch := range s.snapshot.Fragmentos {
		if ch.Kind == "producto" && ch.Catalog != nil {
			chunks = append(chunks, ch)
		}
	}
	minScore := s.minScore
	s.mu.RUnlock()

	if len(chunks) == 0 {
		return nil, false, nil
	}

	qVec, err := s.embedder.Embed(ctx, consulta)
	if err != nil {
		return nil, false, err
	}

	normQuery := NormalizeText(consulta)
	qTokens := Tokenize(consulta)

	type scored struct {
		hit   ProductSearchHit
		score float64
	}
	candidates := make([]scored, 0, len(chunks))

	for _, ch := range chunks {
		cos := CosineSimilarity(qVec, ch.Vector)
		score := cos
		// Refuerzo solo si el nombre exacto del producto aparece en la consulta
		prodNorm := NormalizeText(ch.Catalog.Producto)
		if prodNorm != "" && containsWholePhrase(normQuery, prodNorm) && !hasContradictoryFormulation(qTokens, ch.Catalog.Presentacion) {
			if score < 0.90 {
				score = 0.90
			}
		}
		if score < minScore {
			continue
		}
		candidates = append(candidates, scored{
			score: score,
			hit: ProductSearchHit{
				Producto:       ch.Catalog.Producto,
				Presentacion:   ch.Catalog.Presentacion,
				Categoria:      ch.Catalog.Categoria,
				Laboratorio:    ch.Catalog.Laboratorio,
				PrecioQ:        ch.Catalog.PrecioQ,
				RequiereReceta: ch.Catalog.RequiereReceta,
				Documento:      ch.Catalog.Documento,
				Fila:           ch.Catalog.Fila,
				Fuente:         fmt.Sprintf("%s (fila %d)", ch.Catalog.Documento, ch.Catalog.Fila),
				Similitud:      round4(score),
			},
		})
	}

	sort.Slice(candidates, func(i, j int) bool {
		if candidates[i].score != candidates[j].score {
			return candidates[i].score > candidates[j].score
		}
		return candidates[i].hit.Fila < candidates[j].hit.Fila
	})

	if len(candidates) > k {
		candidates = candidates[:k]
	}

	hits := make([]ProductSearchHit, len(candidates))
	for i, c := range candidates {
		hits[i] = c.hit
	}
	return hits, len(hits) > 0, nil
}

// ConsultarPrecio busca coincidencia exacta en el catálogo sin inventar ni aproximar precios.
func (s *LocalStore) ConsultarPrecio(producto, presentacion string) PriceLookupResult {
	normProd := NormalizeText(producto)
	if normProd == "" {
		return PriceLookupResult{
			Encontrado: false,
			Mensaje:    "Debe indicar el nombre del producto a consultar.",
		}
	}

	s.mu.RLock()
	var items []CatalogItem
	for _, ch := range s.snapshot.Fragmentos {
		if ch.Kind == "producto" && ch.Catalog != nil {
			items = append(items, *ch.Catalog)
		}
	}
	s.mu.RUnlock()

	var matchingProd []CatalogItem
	for _, item := range items {
		if NormalizeText(item.Producto) == normProd {
			matchingProd = append(matchingProd, item)
		}
	}

	// Segundo intento: consulta incluye solo el nombre exacto del producto sin modificadores extra
	if len(matchingProd) == 0 {
		qTokens := Tokenize(producto)
		for _, item := range items {
			pTokens := Tokenize(item.Producto)
			if len(qTokens) > 0 && len(qTokens) == len(pTokens) && sameTokenSet(qTokens, pTokens) {
				matchingProd = append(matchingProd, item)
			}
		}
	}

	if len(matchingProd) == 0 {
		return PriceLookupResult{
			Encontrado: false,
			Mensaje:    fmt.Sprintf("No se encontró el producto %q en el catálogo indexado; no hay precio registrado.", producto),
		}
	}

	normPres := NormalizeText(presentacion)
	if normPres == "" {
		chosen := matchingProd[0]
		precio := chosen.PrecioQ
		receta := chosen.RequiereReceta
		return PriceLookupResult{
			Encontrado:     true,
			Producto:       chosen.Producto,
			Presentacion:   chosen.Presentacion,
			PrecioQ:        &precio,
			RequiereReceta: &receta,
			Documento:      chosen.Documento,
			Fila:           chosen.Fila,
			Fuente:         fmt.Sprintf("%s (fila %d)", chosen.Documento, chosen.Fila),
			Mensaje:        fmt.Sprintf("%s (%s) cuesta Q%.2f según %s fila %d.", chosen.Producto, chosen.Presentacion, chosen.PrecioQ, chosen.Documento, chosen.Fila),
		}
	}

	presTokens := Tokenize(presentacion)
	var disponibles []string
	for _, item := range matchingProd {
		disponibles = append(disponibles, fmt.Sprintf("%s (Q%.2f, %s fila %d)", item.Presentacion, item.PrecioQ, item.Documento, item.Fila))
		itemPresNorm := NormalizeText(item.Presentacion)
		if itemPresNorm == normPres || allTokensPresent(presTokens, itemPresNorm) {
			precio := item.PrecioQ
			receta := item.RequiereReceta
			return PriceLookupResult{
				Encontrado:     true,
				Producto:       item.Producto,
				Presentacion:   item.Presentacion,
				PrecioQ:        &precio,
				RequiereReceta: &receta,
				Documento:      item.Documento,
				Fila:           item.Fila,
				Fuente:         fmt.Sprintf("%s (fila %d)", item.Documento, item.Fila),
				Mensaje:        fmt.Sprintf("%s (%s) cuesta Q%.2f según %s fila %d.", item.Producto, item.Presentacion, item.PrecioQ, item.Documento, item.Fila),
			}
		}
	}

	return PriceLookupResult{
		Encontrado:                false,
		Producto:                  matchingProd[0].Producto,
		PresentacionesDisponibles: disponibles,
		Mensaje: fmt.Sprintf(
			"La presentación %q de %s no figura en el catálogo indexado; no puedo dar un precio para esa presentación.",
			presentacion, matchingProd[0].Producto,
		),
	}
}

// ConsultarPolitica recupera los fragmentos más relevantes de los documentos de políticas.
func (s *LocalStore) ConsultarPolitica(ctx context.Context, pregunta string) ([]PolicyHit, bool, error) {
	if strings.TrimSpace(pregunta) == "" {
		return nil, false, fmt.Errorf("la pregunta de política no puede estar vacía")
	}

	s.mu.RLock()
	var chunks []Chunk
	for _, ch := range s.snapshot.Fragmentos {
		if ch.Kind == "politica" {
			chunks = append(chunks, ch)
		}
	}
	minScore := s.minScore
	s.mu.RUnlock()

	if len(chunks) == 0 {
		return nil, false, nil
	}

	qVec, err := s.embedder.Embed(ctx, pregunta)
	if err != nil {
		return nil, false, err
	}

	type scored struct {
		hit   PolicyHit
		score float64
	}
	var candidates []scored

	for _, ch := range chunks {
		score := CosineSimilarity(qVec, ch.Vector)
		if score < minScore {
			continue
		}
		candidates = append(candidates, scored{
			score: score,
			hit: PolicyHit{
				Documento: ch.Documento,
				Seccion:   ch.Seccion,
				Lineas:    fmt.Sprintf("%d-%d", ch.LineStart, ch.LineEnd),
				Fuente:    fmt.Sprintf("%s — %s (líneas %d-%d)", ch.Documento, ch.Seccion, ch.LineStart, ch.LineEnd),
				Contenido: ch.Text,
				Similitud: round4(score),
			},
		})
	}

	sort.Slice(candidates, func(i, j int) bool {
		if candidates[i].score != candidates[j].score {
			return candidates[i].score > candidates[j].score
		}
		return candidates[i].hit.Documento < candidates[j].hit.Documento
	})

	if len(candidates) > 3 {
		candidates = candidates[:3]
	}

	hits := make([]PolicyHit, len(candidates))
	for i, c := range candidates {
		hits[i] = c.hit
	}
	return hits, len(hits) > 0, nil
}

func containsWholePhrase(haystack, needle string) bool {
	if haystack == needle {
		return true
	}
	padded := " " + haystack + " "
	return strings.Contains(padded, " "+needle+" ")
}

func sameTokenSet(a, b []string) bool {
	setA := make(map[string]struct{}, len(a))
	for _, t := range a {
		setA[t] = struct{}{}
	}
	if len(setA) != len(b) {
		return false
	}
	for _, t := range b {
		if _, ok := setA[t]; !ok {
			return false
		}
	}
	return true
}

func allTokensPresent(tokens []string, targetNorm string) bool {
	if len(tokens) == 0 {
		return false
	}
	padded := " " + targetNorm + " "
	for _, tok := range tokens {
		if !strings.Contains(padded, " "+tok+" ") && !strings.Contains(targetNorm, tok) {
			return false
		}
	}
	return true
}

// hasContradictoryFormulation evita falsos positivos si la consulta pide una forma o dosis distinta (ej. "jarabe" vs "tabletas").
func hasContradictoryFormulation(qTokens []string, catalogPres string) bool {
	presNorm := " " + NormalizeText(catalogPres) + " "
	formWords := map[string]struct{}{
		"jarabe": {}, "gotas": {}, "inyectable": {}, "ampolla": {},
		"crema": {}, "pomada": {}, "gel": {}, "supositorio": {},
		"spray": {}, "suspension": {}, "sobres": {}, "capsulas": {}, "tabletas": {},
	}
	for _, tok := range qTokens {
		if _, isForm := formWords[tok]; isForm {
			if !strings.Contains(presNorm, " "+tok+" ") {
				return true
			}
		}
	}
	return false
}

func round4(v float64) float64 {
	return float64(int(v*10000+0.5)) / 10000
}
