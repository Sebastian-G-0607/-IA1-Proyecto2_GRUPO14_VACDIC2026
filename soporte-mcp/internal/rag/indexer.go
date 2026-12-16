package rag

import (
	"encoding/csv"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
)

// CatalogItem representa una fila exacta del archivo catalogo.csv indexado.
type CatalogItem struct {
	Producto       string  `json:"producto"`
	Presentacion   string  `json:"presentacion"`
	Categoria      string  `json:"categoria"`
	Laboratorio    string  `json:"laboratorio"`
	PrecioQ        float64 `json:"precio_q"`
	RequiereReceta bool    `json:"requiere_receta"`
	Documento      string  `json:"documento"`
	Fila           int     `json:"fila"`
}

// Chunk representa un fragmento indexado con su vector y cita exacta de origen.
type Chunk struct {
	ID         string       `json:"id"`
	Kind       string       `json:"kind"` // "producto" | "politica"
	DocumentID string       `json:"document_id"`
	Documento  string       `json:"documento"`
	Seccion    string       `json:"seccion"`
	Fila       int          `json:"fila,omitempty"`
	LineStart  int          `json:"line_start,omitempty"`
	LineEnd    int          `json:"line_end,omitempty"`
	Text       string       `json:"text"`
	Vector     []float32    `json:"vector"`
	Catalog    *CatalogItem `json:"catalog,omitempty"`
}

// DocumentRecord almacena el documento fuente completo para los recursos MCP.
type DocumentRecord struct {
	ID         string `json:"id"`
	Nombre     string `json:"nombre"`
	Tipo       string `json:"tipo"` // "csv" | "markdown" | "text"
	MIMEType   string `json:"mime_type"`
	Fragmentos int    `json:"fragmentos"`
	Contenido  string `json:"contenido"`
}

// ParseDirectory lee todos los documentos (.csv, .md, .txt) de una carpeta y genera documentos y fragmentos sin vectorizar.
func ParseDirectory(docsDir string, chunkSize int) ([]DocumentRecord, []Chunk, error) {
	if chunkSize <= 100 {
		chunkSize = 800
	}
	entries, err := os.ReadDir(docsDir)
	if err != nil {
		return nil, nil, fmt.Errorf("no se pudo leer el directorio de documentos (%s): %w", docsDir, err)
	}

	sort.Slice(entries, func(i, j int) bool {
		return entries[i].Name() < entries[j].Name()
	})

	var docs []DocumentRecord
	var chunks []Chunk

	for _, entry := range entries {
		if entry.IsDir() {
			continue
		}
		name := entry.Name()
		ext := strings.ToLower(filepath.Ext(name))
		if ext != ".csv" && ext != ".md" && ext != ".txt" {
			continue
		}

		fullPath := filepath.Join(docsDir, name)
		rawBytes, err := os.ReadFile(fullPath)
		if err != nil {
			return nil, nil, fmt.Errorf("error leyendo %s: %w", fullPath, err)
		}
		content := strings.TrimPrefix(string(rawBytes), "\ufeff")

		var fileChunks []Chunk
		var docType, mimeType string

		switch ext {
		case ".csv":
			docType = "csv"
			mimeType = "text/csv; charset=utf-8"
			fileChunks, err = parseCatalogCSV(name, content)
			if err != nil {
				return nil, nil, fmt.Errorf("error procesando CSV %s: %w", name, err)
			}
		case ".md":
			docType = "markdown"
			mimeType = "text/markdown; charset=utf-8"
			fileChunks = parseMarkdownOrText(name, content, chunkSize)
		default:
			docType = "text"
			mimeType = "text/plain; charset=utf-8"
			fileChunks = parseMarkdownOrText(name, content, chunkSize)
		}

		docs = append(docs, DocumentRecord{
			ID:         name,
			Nombre:     name,
			Tipo:       docType,
			MIMEType:   mimeType,
			Fragmentos: len(fileChunks),
			Contenido:  content,
		})
		chunks = append(chunks, fileChunks...)
	}

	if len(docs) == 0 {
		return nil, nil, fmt.Errorf("no se encontraron documentos .csv, .md o .txt en %s", docsDir)
	}

	return docs, chunks, nil
}

func parseCatalogCSV(docName, content string) ([]Chunk, error) {
	reader := csv.NewReader(strings.NewReader(content))
	reader.FieldsPerRecord = -1
	header, err := reader.Read()
	if err == io.EOF {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}

	colIdx := make(map[string]int, len(header))
	for i, col := range header {
		colIdx[NormalizeText(col)] = i
	}

	prodIdx := firstColIndex(colIdx, "producto", "nombre")
	presIdx := firstColIndex(colIdx, "presentacion")
	catIdx := firstColIndex(colIdx, "categoria")
	labIdx := firstColIndex(colIdx, "laboratorio")
	precioIdx := firstColIndex(colIdx, "precio q", "precio venta", "precio")
	recetaIdx := firstColIndex(colIdx, "requiere receta", "receta")

	if prodIdx < 0 || precioIdx < 0 {
		return nil, fmt.Errorf("el CSV %s debe incluir columnas de producto y precio", docName)
	}

	var chunks []Chunk
	rowNum := 1 // fila 1 = encabezado
	for {
		rec, err := reader.Read()
		if err == io.EOF {
			break
		}
		if err != nil {
			return nil, err
		}
		rowNum++
		producto := cellAt(rec, prodIdx)
		if producto == "" {
			continue
		}
		precioStr := strings.TrimPrefix(strings.TrimSpace(cellAt(rec, precioIdx)), "Q")
		precioQ, err := strconv.ParseFloat(strings.TrimSpace(precioStr), 64)
		if err != nil {
			return nil, fmt.Errorf("precio inválido en %s fila %d: %q", docName, rowNum, precioStr)
		}

		presentacion := cellAt(rec, presIdx)
		categoria := cellAt(rec, catIdx)
		laboratorio := cellAt(rec, labIdx)
		receta := parseSpanishBool(cellAt(rec, recetaIdx))

		item := CatalogItem{
			Producto:       producto,
			Presentacion:   presentacion,
			Categoria:      categoria,
			Laboratorio:    laboratorio,
			PrecioQ:        precioQ,
			RequiereReceta: receta,
			Documento:      docName,
			Fila:           rowNum,
		}

		recetaTexto := "no"
		if receta {
			recetaTexto = "sí (requiere receta médica vigente)"
		}
		text := fmt.Sprintf(
			"Producto: %s | Presentación: %s | Categoría: %s | Laboratorio: %s | Precio: Q%.2f | Requiere receta: %s",
			producto, presentacion, categoria, laboratorio, precioQ, recetaTexto,
		)

		chunks = append(chunks, Chunk{
			ID:         fmt.Sprintf("%s:fila-%d", docName, rowNum),
			Kind:       "producto",
			DocumentID: docName,
			Documento:  docName,
			Seccion:    fmt.Sprintf("fila %d", rowNum),
			Fila:       rowNum,
			LineStart:  rowNum,
			LineEnd:    rowNum,
			Text:       text,
			Catalog:    &item,
		})
	}
	return chunks, nil
}

func parseMarkdownOrText(docName, content string, chunkSize int) []Chunk {
	lines := strings.Split(strings.ReplaceAll(content, "\r\n", "\n"), "\n")
	type sectionBlock struct {
		title     string
		startLine int
		endLine   int
		lines     []string
	}

	var sections []sectionBlock
	current := sectionBlock{title: strings.TrimSuffix(docName, filepath.Ext(docName)), startLine: 1}

	for idx, line := range lines {
		lineNum := idx + 1
		trimmed := strings.TrimSpace(line)
		if strings.HasPrefix(trimmed, "#") {
			if len(current.lines) > 0 && strings.TrimSpace(strings.Join(current.lines, "\n")) != "" {
				current.endLine = lineNum - 1
				sections = append(sections, current)
			}
			heading := strings.TrimSpace(strings.TrimLeft(trimmed, "#"))
			current = sectionBlock{
				title:     heading,
				startLine: lineNum,
				lines:     []string{trimmed},
			}
		} else {
			current.lines = append(current.lines, line)
		}
	}
	if len(current.lines) > 0 && strings.TrimSpace(strings.Join(current.lines, "\n")) != "" {
		current.endLine = len(lines)
		sections = append(sections, current)
	}

	var chunks []Chunk
	chunkIdx := 0
	for _, sec := range sections {
		subText := strings.TrimSpace(strings.Join(sec.lines, "\n"))
		if len(subText) <= chunkSize {
			chunkIdx++
			chunks = append(chunks, Chunk{
				ID:         fmt.Sprintf("%s:sec-%d", docName, chunkIdx),
				Kind:       "politica",
				DocumentID: docName,
				Documento:  docName,
				Seccion:    sec.title,
				LineStart:  sec.startLine,
				LineEnd:    sec.endLine,
				Text:       fmt.Sprintf("[%s — %s]\n%s", docName, sec.title, subText),
			})
			continue
		}

		// Partir secciones extensas respetando límites de línea
		var buf []string
		bufLen := 0
		partStart := sec.startLine
		for offset, line := range sec.lines {
			lineNum := sec.startLine + offset
			if bufLen > 0 && bufLen+len(line)+1 > chunkSize {
				chunkIdx++
				joined := strings.TrimSpace(strings.Join(buf, "\n"))
				chunks = append(chunks, Chunk{
					ID:         fmt.Sprintf("%s:sec-%d", docName, chunkIdx),
					Kind:       "politica",
					DocumentID: docName,
					Documento:  docName,
					Seccion:    sec.title,
					LineStart:  partStart,
					LineEnd:    lineNum - 1,
					Text:       fmt.Sprintf("[%s — %s]\n%s", docName, sec.title, joined),
				})
				buf = nil
				bufLen = 0
				partStart = lineNum
			}
			buf = append(buf, line)
			bufLen += len(line) + 1
		}
		if len(buf) > 0 && strings.TrimSpace(strings.Join(buf, "\n")) != "" {
			chunkIdx++
			joined := strings.TrimSpace(strings.Join(buf, "\n"))
			chunks = append(chunks, Chunk{
				ID:         fmt.Sprintf("%s:sec-%d", docName, chunkIdx),
				Kind:       "politica",
				DocumentID: docName,
				Documento:  docName,
				Seccion:    sec.title,
				LineStart:  partStart,
				LineEnd:    sec.endLine,
				Text:       fmt.Sprintf("[%s — %s]\n%s", docName, sec.title, joined),
			})
		}
	}
	return chunks
}

func firstColIndex(colMap map[string]int, candidates ...string) int {
	for _, cand := range candidates {
		if idx, ok := colMap[cand]; ok {
			return idx
		}
	}
	return -1
}

func cellAt(rec []string, idx int) string {
	if idx < 0 || idx >= len(rec) {
		return ""
	}
	return strings.TrimSpace(rec[idx])
}

func parseSpanishBool(val string) bool {
	switch NormalizeText(val) {
	case "si", "true", "1", "t", "yes":
		return true
	default:
		return false
	}
}
