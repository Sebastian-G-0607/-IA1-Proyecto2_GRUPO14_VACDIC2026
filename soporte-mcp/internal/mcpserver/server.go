package mcpserver

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/url"
	"strings"

	"github.com/google/jsonschema-go/jsonschema"
	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/Sebastian-G-0607/IA1-Proyecto2-GRUPO14_VACDIC2026/soporte-mcp/internal/auth"
	"github.com/Sebastian-G-0607/IA1-Proyecto2-GRUPO14_VACDIC2026/soporte-mcp/internal/rag"
)

// --- Esquemas de entrada y salida de las herramientas MCP ---

type BuscarProductoInput struct {
	Consulta string `json:"consulta" jsonschema:"Texto de búsqueda sobre producto, principio activo, categoría o presentación."`
	K        int    `json:"k,omitempty" jsonschema:"Número máximo de resultados a devolver (por defecto 5)."`
}

type BuscarProductoOutput struct {
	Encontrado bool                   `json:"encontrado"`
	Total      int                    `json:"total"`
	Resultados []rag.ProductSearchHit `json:"resultados"`
	Mensaje    string                 `json:"mensaje"`
}

type ConsultarPrecioInput struct {
	Producto     string `json:"producto" jsonschema:"Nombre exacto del producto en el catálogo."`
	Presentacion string `json:"presentacion,omitempty" jsonschema:"Presentación específica opcional del producto."`
}

type ConsultarPoliticaInput struct {
	Pregunta string `json:"pregunta" jsonschema:"Pregunta sobre horarios, sucursales, devoluciones, recetas, pagos, lealtad o entregas."`
}

type ConsultarPoliticaOutput struct {
	Encontrado bool            `json:"encontrado"`
	Total      int             `json:"total"`
	Fragmentos []rag.PolicyHit `json:"fragmentos"`
	Mensaje    string          `json:"mensaje"`
}

type ReindexarCatalogoInput struct {
	Ruta string `json:"ruta,omitempty" jsonschema:"Ruta opcional del directorio con el catálogo y documentos a indexar."`
}

type ReindexarCatalogoOutput struct {
	Ok                bool            `json:"ok"`
	Mensaje           string          `json:"mensaje"`
	EstadoIndice      rag.IndexStatus `json:"estado_indice"`
}

func boolPtr(v bool) *bool { return &v }

// portableOutputSchema genera un JSON Schema de salida con un solo tipo por propiedad
// (eliminando arreglos ["null", X] en campos no nulos u opcionales), evitando advertencias
// en MCP Inspector y asegurando portabilidad con clientes estrictos como Gemini.
func portableOutputSchema[T any]() *jsonschema.Schema {
	schema, err := jsonschema.For[T](nil)
	if err != nil {
		panic(fmt.Sprintf("error generando outputSchema portable: %v", err))
	}
	stripNullableTypes(schema)
	return schema
}

func stripNullableTypes(s *jsonschema.Schema) {
	if s == nil {
		return
	}
	if len(s.Types) > 0 {
		nonNull := make([]string, 0, len(s.Types))
		for _, t := range s.Types {
			if t != "null" {
				nonNull = append(nonNull, t)
			}
		}
		if len(nonNull) == 1 {
			s.Type = nonNull[0]
			s.Types = nil
		}
	}
	for _, prop := range s.Properties {
		stripNullableTypes(prop)
	}
	stripNullableTypes(s.Items)
	for _, def := range s.Defs {
		stripNullableTypes(def)
	}
}

// NewServer construye el servidor MCP oficial de Soporte al Cliente.
func NewServer(store *rag.LocalStore) *mcp.Server {
	server := mcp.NewServer(&mcp.Implementation{
		Name:    "soporte-mcp",
		Version: "0.1.0",
	}, &mcp.ServerOptions{
		Instructions: "Asistente RAG de soporte al cliente para Farmacias Robotín. Responde exclusivamente " +
			"con base en el catálogo y documentos indexados, cita siempre el documento y fila o sección " +
			"de origen, y responde 'no lo sé' cuando la información no esté en el índice. Nunca inventes precios.",
	})

	// 1. buscar_producto
	mcp.AddTool(server, &mcp.Tool{
		Name:         "buscar_producto",
		Description:  "Busca productos en el índice vectorial local del catálogo. Devuelve coincidencias con nombre, presentación, precio, fuente exacta (documento y fila) y puntaje de similitud. Si ninguno supera el umbral, devuelve lista vacía y encontrado=false.",
		OutputSchema: portableOutputSchema[BuscarProductoOutput](),
		Annotations: &mcp.ToolAnnotations{
			Title:           "Buscar producto en catálogo",
			ReadOnlyHint:    true,
			DestructiveHint: boolPtr(false),
			IdempotentHint:  true,
			OpenWorldHint:   boolPtr(false),
		},
	}, func(ctx context.Context, _ *mcp.CallToolRequest, in BuscarProductoInput) (*mcp.CallToolResult, BuscarProductoOutput, error) {
		hits, found, err := store.BuscarProducto(ctx, in.Consulta, in.K)
		if err != nil {
			return nil, BuscarProductoOutput{}, err
		}
		msg := fmt.Sprintf("Se encontraron %d coincidencia(s) en el catálogo.", len(hits))
		if !found || hits == nil {
			hits = []rag.ProductSearchHit{}
			if !found {
				msg = "No lo sé: no se encontraron productos que superen el umbral de similitud en el catálogo indexado."
			}
		}
		return nil, BuscarProductoOutput{
			Encontrado: found,
			Total:      len(hits),
			Resultados: hits,
			Mensaje:    msg,
		}, nil
	})

	// 2. consultar_precio
	mcp.AddTool(server, &mcp.Tool{
		Name:         "consultar_precio",
		Description:  "Devuelve el precio exacto de un producto tal como figura en el catálogo indexado, citando documento y fila. Si el producto o la presentación no existen en el catálogo, devuelve encontrado=false sin aproximar precios.",
		OutputSchema: portableOutputSchema[rag.PriceLookupResult](),
		Annotations: &mcp.ToolAnnotations{
			Title:           "Consultar precio exacto",
			ReadOnlyHint:    true,
			DestructiveHint: boolPtr(false),
			IdempotentHint:  true,
			OpenWorldHint:   boolPtr(false),
		},
	}, func(_ context.Context, _ *mcp.CallToolRequest, in ConsultarPrecioInput) (*mcp.CallToolResult, rag.PriceLookupResult, error) {
		res := store.ConsultarPrecio(in.Producto, in.Presentacion)
		return nil, res, nil
	})

	// 3. consultar_politica
	mcp.AddTool(server, &mcp.Tool{
		Name:         "consultar_politica",
		Description:  "Recupera fragmentos de las políticas de la farmacia (horarios, sucursales, devoluciones, venta con receta, formas de pago, lealtad y entregas) citando el documento y sección de origen.",
		OutputSchema: portableOutputSchema[ConsultarPoliticaOutput](),
		Annotations: &mcp.ToolAnnotations{
			Title:           "Consultar política de farmacia",
			ReadOnlyHint:    true,
			DestructiveHint: boolPtr(false),
			IdempotentHint:  true,
			OpenWorldHint:   boolPtr(false),
		},
	}, func(ctx context.Context, _ *mcp.CallToolRequest, in ConsultarPoliticaInput) (*mcp.CallToolResult, ConsultarPoliticaOutput, error) {
		hits, found, err := store.ConsultarPolitica(ctx, in.Pregunta)
		if err != nil {
			return nil, ConsultarPoliticaOutput{}, err
		}
		msg := fmt.Sprintf("Se recuperaron %d fragmento(s) de política con cita de origen.", len(hits))
		if !found || hits == nil {
			hits = []rag.PolicyHit{}
			if !found {
				msg = "No lo sé: no se encontró información suficiente en los documentos de políticas indexados."
			}
		}
		return nil, ConsultarPoliticaOutput{
			Encontrado: found,
			Total:      len(hits),
			Fragmentos: hits,
			Mensaje:    msg,
		}, nil
	})

	// 4. reindexar_catalogo (solo rol gerente, modifica estado local)
	mcp.AddTool(server, &mcp.Tool{
		Name:         "reindexar_catalogo",
		Description:  "Reconstruye el índice vectorial local a partir de la carpeta de documentos y catálogo especificada (o la configurada por defecto). Exclusiva para el rol gerente y requiere confirmación del usuario.",
		OutputSchema: portableOutputSchema[ReindexarCatalogoOutput](),
		Annotations: &mcp.ToolAnnotations{
			Title:           "Reindexar catálogo RAG",
			ReadOnlyHint:    false,
			DestructiveHint: boolPtr(true),
			IdempotentHint:  true,
			OpenWorldHint:   boolPtr(false),
		},
	}, func(ctx context.Context, _ *mcp.CallToolRequest, in ReindexarCatalogoInput) (*mcp.CallToolResult, ReindexarCatalogoOutput, error) {
		claims, ok := auth.ClaimsFromContext(ctx)
		if !ok || claims.Role != "gerente" {
			role := "desconocido"
			if ok {
				role = claims.Role
			}
			return nil, ReindexarCatalogoOutput{}, fmt.Errorf("acceso denegado: el rol %q no está autorizado para ejecutar reindexar_catalogo (requiere gerente)", role)
		}

		status, err := store.Reindex(ctx, in.Ruta)
		if err != nil {
			return nil, ReindexarCatalogoOutput{}, err
		}
		return nil, ReindexarCatalogoOutput{
			Ok:           true,
			Mensaje:      fmt.Sprintf("Índice reconstruido: %d documentos y %d fragmentos indexados.", status.TotalDocumentos, status.TotalFragmentos),
			EstadoIndice: status,
		}, nil
	})

	// --- Resources (3) ---

	server.AddResource(&mcp.Resource{
		URI:         "soporte://indice",
		Name:        "estado_indice_rag",
		Title:       "Estado del índice vectorial RAG",
		Description: "Metadatos actuales del índice: última indexación, número de documentos y fragmentos, modelo de embeddings, tamaño de fragmento y umbral de similitud.",
		MIMEType:    "application/json",
	}, func(_ context.Context, req *mcp.ReadResourceRequest) (*mcp.ReadResourceResult, error) {
		data, err := json.MarshalIndent(store.Status(), "", "  ")
		if err != nil {
			return nil, err
		}
		return &mcp.ReadResourceResult{
			Contents: []*mcp.ResourceContents{
				{
					URI:      req.Params.URI,
					MIMEType: "application/json",
					Text:     string(data),
				},
			},
		}, nil
	})

	server.AddResource(&mcp.Resource{
		URI:         "soporte://documentos",
		Name:        "documentos_indexados",
		Title:       "Lista de documentos indexados",
		Description: "Identificadores y metadatos de todos los documentos disponibles en el índice RAG.",
		MIMEType:    "application/json",
	}, func(_ context.Context, req *mcp.ReadResourceRequest) (*mcp.ReadResourceResult, error) {
		payload := map[string]any{
			"documentos": store.ListDocuments(),
		}
		data, err := json.MarshalIndent(payload, "", "  ")
		if err != nil {
			return nil, err
		}
		return &mcp.ReadResourceResult{
			Contents: []*mcp.ResourceContents{
				{
					URI:      req.Params.URI,
					MIMEType: "application/json",
					Text:     string(data),
				},
			},
		}, nil
	})

	server.AddResourceTemplate(&mcp.ResourceTemplate{
		URITemplate: "soporte://documentos/{id}",
		Name:        "contenido_documento",
		Title:       "Contenido completo de un documento fuente",
		Description: "Permite leer el documento completo citado por las herramientas RAG usando su identificador.",
		MIMEType:    "text/plain",
	}, func(_ context.Context, req *mcp.ReadResourceRequest) (*mcp.ReadResourceResult, error) {
		const prefix = "soporte://documentos/"
		if !strings.HasPrefix(req.Params.URI, prefix) {
			return nil, mcp.ResourceNotFoundError(req.Params.URI)
		}
		rawID := strings.TrimPrefix(req.Params.URI, prefix)
		docID, err := url.PathUnescape(rawID)
		if err != nil || docID == "" {
			return nil, mcp.ResourceNotFoundError(req.Params.URI)
		}
		doc, found := store.GetDocument(docID)
		if !found {
			return nil, mcp.ResourceNotFoundError(req.Params.URI)
		}
		return &mcp.ReadResourceResult{
			Contents: []*mcp.ResourceContents{
				{
					URI:      req.Params.URI,
					MIMEType: doc.MIMEType,
					Text:     doc.Contenido,
				},
			},
		}, nil
	})

	// --- Prompts (2) ---

	server.AddPrompt(&mcp.Prompt{
		Name:        "atencion_cliente",
		Title:       "Atención al cliente basada en catálogo y políticas",
		Description: "Plantilla para responder consultas de clientes únicamente con información recuperada del catálogo o políticas y citando la fuente.",
		Arguments: []*mcp.PromptArgument{
			{
				Name:        "pregunta",
				Description: "Pregunta del cliente sobre precios, productos o políticas de la farmacia.",
				Required:    true,
			},
		},
	}, func(_ context.Context, req *mcp.GetPromptRequest) (*mcp.GetPromptResult, error) {
		pregunta := strings.TrimSpace(req.Params.Arguments["pregunta"])
		if pregunta == "" {
			return nil, errors.New("el argumento 'pregunta' es obligatorio")
		}
		text := fmt.Sprintf(
			"Responde la siguiente consulta del cliente usando exclusivamente las herramientas de Soporte (`consultar_precio`, `buscar_producto`, `consultar_politica`):\n"+
				"Pregunta: %s\n\n"+
				"Reglas estrictas:\n"+
				"1. Para precios, verifica siempre con `consultar_precio` o `buscar_producto`. Jamás aproximes ni inventes precios.\n"+
				"2. Cita explícitamente el documento y la fila o sección de donde salió cada dato.\n"+
				"3. Si las herramientas devuelven `encontrado = false` o no superan el umbral, responde exactamente que no lo sabes o que no figura en el catálogo/políticas.\n"+
				"4. Nunca recomiendes medicamentos con receta para diagnóstico.",
			pregunta,
		)
		return &mcp.GetPromptResult{
			Description: "Guía de atención estrictamente respaldada por el índice RAG",
			Messages: []*mcp.PromptMessage{
				{
					Role:    mcp.Role("user"),
					Content: &mcp.TextContent{Text: text},
				},
			},
		}, nil
	})

	server.AddPrompt(&mcp.Prompt{
		Name:        "comparar_productos",
		Title:       "Comparar dos productos del catálogo",
		Description: "Compara presentación, laboratorio, requisito de receta y precio exacto de dos productos del catálogo citando ambas fuentes.",
		Arguments: []*mcp.PromptArgument{
			{
				Name:        "producto_a",
				Description: "Nombre del primer producto a comparar.",
				Required:    true,
			},
			{
				Name:        "producto_b",
				Description: "Nombre del segundo producto a comparar.",
				Required:    true,
			},
		},
	}, func(_ context.Context, req *mcp.GetPromptRequest) (*mcp.GetPromptResult, error) {
		prodA := strings.TrimSpace(req.Params.Arguments["producto_a"])
		prodB := strings.TrimSpace(req.Params.Arguments["producto_b"])
		if prodA == "" || prodB == "" {
			return nil, errors.New("los argumentos 'producto_a' y 'producto_b' son obligatorios")
		}
		text := fmt.Sprintf(
			"Compara los productos '%s' y '%s' del catálogo de Farmacias Robotín.\n"+
				"1. Llama a `buscar_producto` y `consultar_precio` para '%s' y para '%s'.\n"+
				"2. Presenta una tabla comparativa con presentación, categoría, laboratorio, precio exacto en quetzales y si requiere receta.\n"+
				"3. Cita el documento y número de fila exacto de cada producto. Si alguno no está en el catálogo, indícalo claramente sin inventar sus datos.",
			prodA, prodB, prodA, prodB,
		)
		return &mcp.GetPromptResult{
			Description: "Comparación de productos basada en catálogo oficial",
			Messages: []*mcp.PromptMessage{
				{
					Role:    mcp.Role("user"),
					Content: &mcp.TextContent{Text: text},
				},
			},
		}, nil
	})

	return server
}
