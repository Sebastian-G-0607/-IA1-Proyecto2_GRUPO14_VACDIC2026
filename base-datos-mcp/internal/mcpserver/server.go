// Package mcpserver expone la tarjeta MCP de Base de datos.
package mcpserver

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/url"
	"strings"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/Sebastian-G-0607/IA1-Proyecto2-GRUPO14_VACDIC2026/base-datos-mcp/internal/auth"
	"github.com/Sebastian-G-0607/IA1-Proyecto2-GRUPO14_VACDIC2026/base-datos-mcp/internal/config"
	"github.com/Sebastian-G-0607/IA1-Proyecto2-GRUPO14_VACDIC2026/base-datos-mcp/internal/db"
)

// Version es la versión del servidor MCP.
const Version = "0.1.0"

// --- Entradas de las herramientas ---

type ListarVistasInput struct{}

type DescribirVistaInput struct {
	Nombre string `json:"nombre" jsonschema:"Nombre de la tabla o vista visible para el rol (por ejemplo vista_catalogo_publico)."`
}

type ConsultarInput struct {
	SQL    string `json:"sql" jsonschema:"Una única sentencia SELECT o WITH ... SELECT. No se permiten INSERT, UPDATE, DELETE, DDL ni varias sentencias separadas por punto y coma."`
	Limite int    `json:"limite,omitempty" jsonschema:"Número máximo de filas a devolver. Si se omite se usa el valor por defecto; nunca puede superar el máximo configurado en el servidor."`
}

type ExplicarConsultaInput struct {
	SQL string `json:"sql" jsonschema:"Sentencia SELECT o WITH ... SELECT cuya planificación se desea ver. No se ejecuta."`
}

// --- Salidas de las herramientas ---

type ListarVistasOutput struct {
	Rol     string        `json:"rol"`
	Vistas  []db.Relacion `json:"vistas"`
	Total   int           `json:"total"`
	Mensaje string        `json:"mensaje"`
}

type ConsultarOutput struct {
	Columnas       []string `json:"columnas"`
	Filas          [][]any  `json:"filas"`
	NumFilas       int      `json:"num_filas"`
	Truncado       bool     `json:"truncado"`
	LimiteAplicado int      `json:"limite_aplicado"`
	SQL            string   `json:"sql_ejecutado"`
	Tabla          string   `json:"tabla_markdown"`
	Mensaje        string   `json:"mensaje,omitempty"`
}

type ExplicarConsultaOutput struct {
	SQL  string `json:"sql"`
	Plan string `json:"plan"`
	Nota string `json:"nota"`
}

func boolPtr(v bool) *bool { return &v }

// NuevoServidor construye el servidor MCP de Base de datos. Si
// incluirExplicar es true registra la tool explicar_consulta (solo gerente).
func NuevoServidor(mgr *db.Manager, incluirExplicar bool) *mcp.Server {
	server := mcp.NewServer(&mcp.Implementation{
		Name:    "base-datos-mcp",
		Version: Version,
	}, &mcp.ServerOptions{
		Instructions: "Servidor MCP de solo lectura de la base de datos de la farmacia. " +
			"La identidad y el rol provienen únicamente del JWT validado: el cliente " +
			"solo ve el catálogo público, el farmacéutico ve catálogo, inventario y " +
			"sucursales, y el gerente puede leer todas las tablas. Antes de consultar, " +
			"lista y describe las vistas disponibles para no inventar tablas ni columnas. " +
			"Nunca ejecutes INSERT, UPDATE, DELETE ni DDL: el servidor solo acepta un SELECT.",
	})

	mcp.AddTool(server, &mcp.Tool{
		Name:        "listar_vistas",
		Description: "Lista las tablas y vistas que el usuario de PostgreSQL del rol del token puede leer. El cliente solo verá el catálogo público; el farmacéutico el catálogo, inventario y sucursales; el gerente todo. Devuelve nombre, tipo y descripción.",
		Annotations: &mcp.ToolAnnotations{
			Title:           "Listar tablas y vistas visibles para el rol",
			ReadOnlyHint:    true,
			DestructiveHint: boolPtr(false),
			IdempotentHint:  true,
			OpenWorldHint:   boolPtr(false),
		},
	}, func(ctx context.Context, _ *mcp.CallToolRequest, _ ListarVistasInput) (*mcp.CallToolResult, ListarVistasOutput, error) {
		role, err := rolDeContexto(ctx)
		if err != nil {
			return nil, ListarVistasOutput{}, err
		}
		relaciones, err := mgr.ListarRelaciones(ctx, role)
		if err != nil {
			return nil, ListarVistasOutput{}, err
		}
		return nil, ListarVistasOutput{
			Rol:     role,
			Vistas:  relaciones,
			Total:   len(relaciones),
			Mensaje: fmt.Sprintf("El rol %s puede leer %d tabla(s)/vista(s).", role, len(relaciones)),
		}, nil
	})

	mcp.AddTool(server, &mcp.Tool{
		Name:        "describir_vista",
		Description: "Devuelve columnas, tipos, descripción y un ejemplo de consulta de una tabla o vista visible para el rol. Úsala antes de consultar para no inventar nombres de columnas.",
		Annotations: &mcp.ToolAnnotations{
			Title:           "Describir una tabla o vista",
			ReadOnlyHint:    true,
			DestructiveHint: boolPtr(false),
			IdempotentHint:  true,
			OpenWorldHint:   boolPtr(false),
		},
	}, func(ctx context.Context, _ *mcp.CallToolRequest, in DescribirVistaInput) (*mcp.CallToolResult, db.DefinicionVista, error) {
		role, err := rolDeContexto(ctx)
		if err != nil {
			return nil, db.DefinicionVista{}, err
		}
		def, err := mgr.DescribirRelacion(ctx, role, in.Nombre)
		if err != nil {
			if errors.Is(err, db.ErrRelacionNoVisible) {
				return nil, db.DefinicionVista{}, fmt.Errorf("la vista '%s' no existe o el rol no tiene permiso para leerla", in.Nombre)
			}
			return nil, db.DefinicionVista{}, err
		}
		return nil, def, nil
	})

	mcp.AddTool(server, &mcp.Tool{
		Name:        "consultar",
		Description: "Ejecuta una única sentencia SELECT (o WITH ... SELECT) con el usuario de PostgreSQL del rol del token. Corre en una transacción de solo lectura, con tiempo máximo y límite de filas. No acepta INSERT, UPDATE, DELETE, DDL ni sentencias encadenadas. Devuelve columnas, filas, número de filas, si hubo truncamiento y el SQL ejecutado.",
		Annotations: &mcp.ToolAnnotations{
			Title:           "Consultar la base de la farmacia (solo SELECT)",
			ReadOnlyHint:    true,
			DestructiveHint: boolPtr(false),
			IdempotentHint:  true,
			OpenWorldHint:   boolPtr(false),
		},
	}, func(ctx context.Context, _ *mcp.CallToolRequest, in ConsultarInput) (*mcp.CallToolResult, ConsultarOutput, error) {
		role, err := rolDeContexto(ctx)
		if err != nil {
			return nil, ConsultarOutput{}, err
		}
		res, err := mgr.Consultar(ctx, role, in.SQL, in.Limite)
		if err != nil {
			return nil, ConsultarOutput{}, err
		}
		mensaje := fmt.Sprintf("Se devolvieron %d fila(s).", res.NumFilas)
		if res.Truncado {
			mensaje = fmt.Sprintf(
				"Se devolvieron las primeras %d fila(s); el resultado fue truncado al límite de %d fila(s).",
				res.NumFilas, res.LimiteAplicado,
			)
		}
		return nil, ConsultarOutput{
			Columnas:       res.Columnas,
			Filas:          res.Filas,
			NumFilas:       res.NumFilas,
			Truncado:       res.Truncado,
			LimiteAplicado: res.LimiteAplicado,
			SQL:            res.SQL,
			Tabla:          construirTablaMarkdown(res.Columnas, res.Filas),
			Mensaje:        mensaje,
		}, nil
	})

	if incluirExplicar {
		mcp.AddTool(server, &mcp.Tool{
			Name:        "explicar_consulta",
			Description: "Solo rol gerente. Devuelve el plan de ejecución de una consulta SELECT mediante EXPLAIN sin ANALYZE; no ejecuta la consulta. Se usa para entender el costo y los accesos que haría PostgreSQL.",
			Annotations: &mcp.ToolAnnotations{
				Title:           "Explicar plan de consulta (solo gerente)",
				ReadOnlyHint:    true,
				DestructiveHint: boolPtr(false),
				IdempotentHint:  true,
				OpenWorldHint:   boolPtr(false),
			},
		}, func(ctx context.Context, _ *mcp.CallToolRequest, in ExplicarConsultaInput) (*mcp.CallToolResult, ExplicarConsultaOutput, error) {
			role, err := rolDeContexto(ctx)
			if err != nil {
				return nil, ExplicarConsultaOutput{}, err
			}
			if role != config.RolGerente {
				return nil, ExplicarConsultaOutput{}, errors.New("acceso denegado: explicar_consulta requiere el rol gerente")
			}
			res, err := mgr.Explicar(ctx, role, in.SQL)
			if err != nil {
				return nil, ExplicarConsultaOutput{}, err
			}
			return nil, ExplicarConsultaOutput{
				SQL:  res.SQL,
				Plan: res.Plan,
				Nota: "Plan obtenido con EXPLAIN sin ANALYZE; la consulta no fue ejecutada.",
			}, nil
		})
	}

	// --- Resources (1 fijo + 1 plantilla) ---

	server.AddResource(&mcp.Resource{
		URI:         "bd://vistas",
		Name:        "vistas_visibles",
		Title:       "Tablas y vistas visibles para el rol",
		Description: "Lista las tablas y vistas sobre las que el usuario de PostgreSQL del rol del token tiene SELECT, con una descripción breve de cada una.",
		MIMEType:    "application/json",
	}, func(ctx context.Context, req *mcp.ReadResourceRequest) (*mcp.ReadResourceResult, error) {
		role, err := rolDeContexto(ctx)
		if err != nil {
			return nil, err
		}
		relaciones, err := mgr.ListarRelaciones(ctx, role)
		if err != nil {
			return nil, err
		}
		data, err := json.MarshalIndent(map[string]any{
			"rol":    role,
			"total":  len(relaciones),
			"vistas": relaciones,
		}, "", "  ")
		if err != nil {
			return nil, err
		}
		return &mcp.ReadResourceResult{
			Contents: []*mcp.ResourceContents{{
				URI:      req.Params.URI,
				MIMEType: "application/json",
				Text:     string(data),
			}},
		}, nil
	})

	server.AddResourceTemplate(&mcp.ResourceTemplate{
		URITemplate: "bd://vistas/{nombre}",
		Name:        "definicion_vista",
		Title:       "Definición de una tabla o vista",
		Description: "Columnas, tipos, descripción y ejemplo de consulta de una tabla o vista visible para el rol. Reemplaza {nombre} por el nombre de la vista, por ejemplo bd://vistas/vista_catalogo_publico.",
		MIMEType:    "application/json",
	}, func(ctx context.Context, req *mcp.ReadResourceRequest) (*mcp.ReadResourceResult, error) {
		role, err := rolDeContexto(ctx)
		if err != nil {
			return nil, err
		}
		const prefijo = "bd://vistas/"
		if !strings.HasPrefix(req.Params.URI, prefijo) {
			return nil, mcp.ResourceNotFoundError(req.Params.URI)
		}
		nombre, err := url.PathUnescape(strings.TrimPrefix(req.Params.URI, prefijo))
		if err != nil || strings.TrimSpace(nombre) == "" {
			return nil, mcp.ResourceNotFoundError(req.Params.URI)
		}
		def, err := mgr.DescribirRelacion(ctx, role, nombre)
		if err != nil {
			if errors.Is(err, db.ErrRelacionNoVisible) {
				return nil, mcp.ResourceNotFoundError(req.Params.URI)
			}
			return nil, err
		}
		data, err := json.MarshalIndent(def, "", "  ")
		if err != nil {
			return nil, err
		}
		return &mcp.ReadResourceResult{
			Contents: []*mcp.ResourceContents{{
				URI:      req.Params.URI,
				MIMEType: "application/json",
				Text:     string(data),
			}},
		}, nil
	})

	// --- Prompt ---

	server.AddPrompt(&mcp.Prompt{
		Name:        "pregunta_a_sql",
		Title:       "Convertir una pregunta en SQL de solo lectura",
		Description: "Guía al modelo para revisar primero las vistas disponibles, escribir una única sentencia SELECT, ejecutarla y mostrar el SQL usado y los resultados.",
		Arguments: []*mcp.PromptArgument{{
			Name:        "pregunta",
			Description: "Pregunta de negocio que se desea responder con datos de la farmacia.",
			Required:    true,
		}},
	}, func(_ context.Context, req *mcp.GetPromptRequest) (*mcp.GetPromptResult, error) {
		pregunta := strings.TrimSpace(req.Params.Arguments["pregunta"])
		if pregunta == "" {
			return nil, errors.New("el argumento 'pregunta' es obligatorio")
		}
		texto := fmt.Sprintf(
			"Responde la siguiente pregunta usando la tarjeta MCP de Base de datos de la farmacia:\n%s\n\n"+
				"Reglas:\n"+
				"1. Antes de escribir SQL, llama a listar_vistas y luego a describir_vista sobre las tablas o vistas que necesites. Usa únicamente columnas que existan.\n"+
				"2. Escribe una sola sentencia SELECT (puede empezar con WITH). No uses INSERT, UPDATE, DELETE, DDL ni varias sentencias.\n"+
				"3. Ejecuta la consulta con consultar. Indica un límite razonable y ten en cuenta si el resultado aparece truncado.\n"+
				"4. Muestra siempre el SQL usado y presenta los resultados con sus nombres de columna.\n"+
				"5. Si el rol no tiene permiso para leer algún dato o no hay información, dilo claramente y no inventes valores.\n"+
				"6. El rol cliente solo puede ver el catálogo público; no intentes acceder a ventas, clientes, costos ni existencias exactas.",
			pregunta,
		)
		return &mcp.GetPromptResult{
			Description: "Plantilla para consultar la base de la farmacia sin salir del rol del token",
			Messages: []*mcp.PromptMessage{{
				Role:    mcp.Role("user"),
				Content: &mcp.TextContent{Text: texto},
			}},
		}, nil
	})

	return server
}

func rolDeContexto(ctx context.Context) (string, error) {
	claims, ok := auth.ClaimsDesdeContexto(ctx)
	if !ok || claims.Role == "" {
		return "", errors.New("solicitud sin identidad autenticada")
	}
	return claims.Role, nil
}

func construirTablaMarkdown(columnas []string, filas [][]any) string {
	if len(columnas) == 0 {
		return ""
	}
	var b strings.Builder
	b.WriteString("| ")
	for i, c := range columnas {
		if i > 0 {
			b.WriteString(" | ")
		}
		b.WriteString(escaparCelda(c))
	}
	b.WriteString(" |\n|")
	for range columnas {
		b.WriteString(" --- |")
	}
	b.WriteString("\n")
	for _, fila := range filas {
		b.WriteString("| ")
		for i := range columnas {
			if i > 0 {
				b.WriteString(" | ")
			}
			if i < len(fila) {
				b.WriteString(escaparCelda(textoDeCelda(fila[i])))
			}
		}
		b.WriteString(" |\n")
	}
	return b.String()
}

func textoDeCelda(v any) string {
	if v == nil {
		return "NULL"
	}
	switch x := v.(type) {
	case string:
		return x
	case []byte:
		return string(x)
	default:
		b, err := json.Marshal(v)
		if err != nil {
			return fmt.Sprint(v)
		}
		s := string(b)
		if len(s) >= 2 && s[0] == '"' && s[len(s)-1] == '"' {
			return s[1 : len(s)-1]
		}
		return s
	}
}

func escaparCelda(s string) string {
	s = strings.ReplaceAll(s, "|", "\\|")
	s = strings.ReplaceAll(s, "\r\n", "<br>")
	s = strings.ReplaceAll(s, "\n", "<br>")
	return s
}
