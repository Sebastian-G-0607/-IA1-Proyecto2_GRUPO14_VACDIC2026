package rag

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"hash/fnv"
	"io"
	"math"
	"net/http"
	"strings"
	"time"
)

// Embedder genera vectores normalizados para recuperación semántica.
type Embedder interface {
	Embed(ctx context.Context, text string) ([]float32, error)
	EmbedBatch(ctx context.Context, texts []string) ([][]float32, error)
	ModelName() string
}

// OllamaEmbedder consume la API local de embeddings de Ollama (/api/embed).
type OllamaEmbedder struct {
	baseURL string
	model   string
	client  *http.Client
}

// NewOllamaEmbedder crea un cliente HTTP para generar embeddings con Ollama.
func NewOllamaEmbedder(baseURL, model string) *OllamaEmbedder {
	return &OllamaEmbedder{
		baseURL: strings.TrimRight(baseURL, "/"),
		model:   model,
		client:  &http.Client{Timeout: 45 * time.Second},
	}
}

func (o *OllamaEmbedder) ModelName() string {
	return o.model
}

type ollamaEmbedReq struct {
	Model string   `json:"model"`
	Input []string `json:"input"`
}

type ollamaEmbedResp struct {
	Embeddings [][]float32 `json:"embeddings"`
	Error      string      `json:"error,omitempty"`
}

type ollamaLegacyReq struct {
	Model  string `json:"model"`
	Prompt string `json:"prompt"`
}

type ollamaLegacyResp struct {
	Embedding []float32 `json:"embedding"`
}

func (o *OllamaEmbedder) Embed(ctx context.Context, text string) ([]float32, error) {
	vecs, err := o.EmbedBatch(ctx, []string{text})
	if err != nil {
		return nil, err
	}
	if len(vecs) == 0 {
		return nil, fmt.Errorf("ollama devolvió cero embeddings")
	}
	return vecs[0], nil
}

func (o *OllamaEmbedder) EmbedBatch(ctx context.Context, texts []string) ([][]float32, error) {
	if len(texts) == 0 {
		return nil, nil
	}
	payload, err := json.Marshal(ollamaEmbedReq{Model: o.model, Input: texts})
	if err != nil {
		return nil, err
	}

	req, err := http.NewRequestWithContext(ctx, http.MethodPost, o.baseURL+"/api/embed", bytes.NewReader(payload))
	if err != nil {
		return nil, err
	}
	req.Header.Set("Content-Type", "application/json")

	resp, err := o.client.Do(req)
	if err != nil {
		return nil, fmt.Errorf("error conectando con Ollama (%s): %w", o.baseURL, err)
	}
	defer resp.Body.Close()

	if resp.StatusCode == http.StatusNotFound {
		return o.embedBatchLegacy(ctx, texts)
	}

	body, err := io.ReadAll(resp.Body)
	if err != nil {
		return nil, err
	}
	if resp.StatusCode != http.StatusOK {
		return nil, fmt.Errorf("ollama /api/embed respondió %d: %s", resp.StatusCode, strings.TrimSpace(string(body)))
	}

	var parsed ollamaEmbedResp
	if err := json.Unmarshal(body, &parsed); err != nil {
		return nil, fmt.Errorf("respuesta inválida de ollama /api/embed: %w", err)
	}
	if parsed.Error != "" {
		return nil, fmt.Errorf("error de ollama: %s", parsed.Error)
	}
	if len(parsed.Embeddings) != len(texts) {
		return nil, fmt.Errorf("ollama devolvió %d embeddings para %d textos", len(parsed.Embeddings), len(texts))
	}
	for i := range parsed.Embeddings {
		NormalizeL2(parsed.Embeddings[i])
	}
	return parsed.Embeddings, nil
}

func (o *OllamaEmbedder) embedBatchLegacy(ctx context.Context, texts []string) ([][]float32, error) {
	out := make([][]float32, 0, len(texts))
	for _, txt := range texts {
		payload, err := json.Marshal(ollamaLegacyReq{Model: o.model, Prompt: txt})
		if err != nil {
			return nil, err
		}
		req, err := http.NewRequestWithContext(ctx, http.MethodPost, o.baseURL+"/api/embeddings", bytes.NewReader(payload))
		if err != nil {
			return nil, err
		}
		req.Header.Set("Content-Type", "application/json")
		resp, err := o.client.Do(req)
		if err != nil {
			return nil, fmt.Errorf("error conectando con Ollama legacy (%s): %w", o.baseURL, err)
		}
		body, readErr := io.ReadAll(resp.Body)
		resp.Body.Close()
		if readErr != nil {
			return nil, readErr
		}
		if resp.StatusCode != http.StatusOK {
			return nil, fmt.Errorf("ollama /api/embeddings respondió %d: %s", resp.StatusCode, strings.TrimSpace(string(body)))
		}
		var parsed ollamaLegacyResp
		if err := json.Unmarshal(body, &parsed); err != nil {
			return nil, err
		}
		NormalizeL2(parsed.Embedding)
		out = append(out, parsed.Embedding)
	}
	return out, nil
}

// DeterministicEmbedder genera embeddings locales deterministas sin servicios externos para CI/tests.
type DeterministicEmbedder struct {
	dims int
}

// NewDeterministicEmbedder construye un embedder de n-gramas léxicos para pruebas automatizadas.
func NewDeterministicEmbedder(dims int) *DeterministicEmbedder {
	if dims <= 0 {
		dims = 256
	}
	return &DeterministicEmbedder{dims: dims}
}

func (d *DeterministicEmbedder) ModelName() string {
	return "deterministic-test-embedder"
}

func (d *DeterministicEmbedder) Embed(_ context.Context, text string) ([]float32, error) {
	vec := make([]float32, d.dims)
	tokens := Tokenize(text)
	for _, tok := range tokens {
		addHashedFeature(vec, "w:"+tok, 2.5)
		runes := []rune(tok)
		if len(runes) >= 3 {
			for i := 0; i <= len(runes)-3; i++ {
				addHashedFeature(vec, "g3:"+string(runes[i:i+3]), 0.8)
			}
		}
	}
	for i := 0; i+1 < len(tokens); i++ {
		addHashedFeature(vec, "bg:"+tokens[i]+"_"+tokens[i+1], 1.5)
	}
	NormalizeL2(vec)
	return vec, nil
}

func (d *DeterministicEmbedder) EmbedBatch(ctx context.Context, texts []string) ([][]float32, error) {
	out := make([][]float32, 0, len(texts))
	for _, txt := range texts {
		v, err := d.Embed(ctx, txt)
		if err != nil {
			return nil, err
		}
		out = append(out, v)
	}
	return out, nil
}

func addHashedFeature(vec []float32, feat string, weight float32) {
	h := fnv.New32a()
	_, _ = h.Write([]byte(feat))
	sum := h.Sum32()
	idx := int(sum % uint32(len(vec)))
	sign := float32(1.0)
	if (sum>>31)&1 == 1 {
		sign = -1.0
	}
	vec[idx] += sign * weight
}

// NormalizeL2 normaliza un vector en su lugar a norma euclidiana 1.
func NormalizeL2(vec []float32) {
	var sum float64
	for _, v := range vec {
		sum += float64(v) * float64(v)
	}
	if sum <= 0 {
		return
	}
	inv := float32(1.0 / math.Sqrt(sum))
	for i := range vec {
		vec[i] *= inv
	}
}

// CosineSimilarity calcula similitud coseno entre dos vectores de igual dimensión.
func CosineSimilarity(a, b []float32) float64 {
	if len(a) == 0 || len(a) != len(b) {
		return 0
	}
	var dot, normA, normB float64
	for i := range a {
		fa := float64(a[i])
		fb := float64(b[i])
		dot += fa * fb
		normA += fa * fa
		normB += fb * fb
	}
	if normA <= 0 || normB <= 0 {
		return 0
	}
	return dot / (math.Sqrt(normA) * math.Sqrt(normB))
}
