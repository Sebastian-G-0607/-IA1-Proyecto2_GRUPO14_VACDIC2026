// Package sqlguard valida que el SQL recibido por MCP sea una única sentencia
// de lectura. No sustituye los permisos de PostgreSQL: es una defensa adicional.
package sqlguard

import (
	"errors"
	"fmt"
	"strings"
)

// palabrasProhibidas son palabras clave que no pueden aparecer fuera de
// literales, identificadores entrecomillados ni comentarios.
var palabrasProhibidas = map[string]struct{}{
	"insert": {}, "update": {}, "delete": {}, "merge": {}, "upsert": {},
	"create": {}, "alter": {}, "drop": {}, "truncate": {}, "rename": {},
	"grant": {}, "revoke": {}, "copy": {}, "call": {}, "do": {},
	"execute": {}, "prepare": {}, "deallocate": {}, "vacuum": {},
	"analyze": {}, "reindex": {}, "cluster": {}, "refresh": {}, "lock": {},
	"listen": {}, "notify": {}, "unlisten": {}, "load": {}, "discard": {},
	"checkpoint": {}, "begin": {}, "commit": {}, "rollback": {}, "savepoint": {},
	"release": {}, "start": {}, "set": {}, "reset": {}, "show": {}, "into": {},
}

// ValidateSelect devuelve la sentencia lista para ejecutar. Acepta únicamente
// una sentencia que empiece por SELECT o WITH, sin sentencias encadenadas.
func ValidateSelect(raw string, maxLength int) (string, error) {
	sql := strings.TrimSpace(raw)
	if sql == "" {
		return "", errors.New("la consulta SQL está vacía")
	}
	if maxLength > 0 && len(sql) > maxLength {
		return "", fmt.Errorf("la consulta SQL excede el tamaño máximo permitido (%d bytes)", maxLength)
	}

	mask := codigoMask(sql)
	var cleaned strings.Builder
	cleaned.Grow(len(sql))
	for i := 0; i < len(sql); i++ {
		if mask[i] {
			cleaned.WriteByte(sql[i])
		} else {
			cleaned.WriteByte(' ')
		}
	}
	limpio := cleaned.String()

	// Localiza el último carácter de código. Si es ';', se elimina y se
	// descartan los comentarios/espacios que queden detrás.
	ultimo := -1
	for i := len(sql) - 1; i >= 0; i-- {
		if mask[i] && !isSpace(sql[i]) {
			ultimo = i
			break
		}
	}
	if ultimo < 0 {
		return "", errors.New("la consulta SQL no contiene código")
	}
	if sql[ultimo] == ';' {
		sql = strings.TrimSpace(sql[:ultimo])
		// El carácter anterior al ';' debe ser código; si no, la consulta
		// quedaría vacía o tendría un punto y coma suelto.
		if strings.Contains(limpio[:ultimo], ";") {
			return "", errors.New("solo se permite una sentencia SELECT por llamada")
		}
	} else if strings.Contains(limpio, ";") {
		return "", errors.New("solo se permite una sentencia SELECT por llamada")
	}
	if sql == "" {
		return "", errors.New("la consulta SQL está vacía")
	}

	tokens := palabras(limpio)
	if len(tokens) == 0 {
		return "", errors.New("la consulta SQL no contiene una sentencia SELECT")
	}
	primera := tokens[0]
	if primera != "select" && primera != "with" {
		return "", errors.New("solo se permiten consultas SELECT (o WITH ... SELECT)")
	}
	for _, token := range tokens {
		if _, prohibida := palabrasProhibidas[token]; prohibida {
			return "", fmt.Errorf(
				"la consulta contiene la palabra reservada '%s'; solo se permiten lecturas SELECT",
				token,
			)
		}
	}
	return sql, nil
}

// codigoMask marca con true los bytes que forman parte de código SQL, y con
// false los literales, identificadores entrecomillados y comentarios.
func codigoMask(s string) []bool {
	mask := make([]bool, len(s))
	n := len(s)
	i := 0
	for i < n {
		c := s[i]
		switch {
		case c == '\'':
			escape := i > 0 && (s[i-1] == 'E' || s[i-1] == 'e') &&
				(i < 2 || !esCaracterIdent(s[i-2]))
			i = saltarLiteral(s, i, escape)
		case c == '"':
			i = saltarIdentificador(s, i)
		case c == '-' && i+1 < n && s[i+1] == '-':
			// Comentario de línea: se ignora hasta el salto de línea.
			i += 2
			for i < n && s[i] != '\n' {
				i++
			}
		case c == '/' && i+1 < n && s[i+1] == '*':
			i = saltarComentarioBloque(s, i)
		case c == '$':
			if etiqueta, ok := etiquetaDollarQuote(s, i); ok {
				i = saltarDollarQuote(s, i, etiqueta)
			} else {
				mask[i] = true
				i++
			}
		default:
			mask[i] = true
			i++
		}
	}
	return mask
}

func saltarLiteral(s string, inicio int, escape bool) int {
	i := inicio + 1
	for i < len(s) {
		if escape && s[i] == '\\' {
			i += 2
			continue
		}
		if s[i] == '\'' {
			if i+1 < len(s) && s[i+1] == '\'' {
				i += 2
				continue
			}
			return i + 1
		}
		i++
	}
	return len(s)
}

func saltarIdentificador(s string, inicio int) int {
	i := inicio + 1
	for i < len(s) {
		if s[i] == '"' {
			if i+1 < len(s) && s[i+1] == '"' {
				i += 2
				continue
			}
			return i + 1
		}
		i++
	}
	return len(s)
}

func saltarComentarioBloque(s string, inicio int) int {
	profundidad := 1
	i := inicio + 2
	for i < len(s) && profundidad > 0 {
		if i+1 < len(s) && s[i] == '/' && s[i+1] == '*' {
			profundidad++
			i += 2
			continue
		}
		if i+1 < len(s) && s[i] == '*' && s[i+1] == '/' {
			profundidad--
			i += 2
			continue
		}
		i++
	}
	return i
}

func etiquetaDollarQuote(s string, inicio int) (string, bool) {
	i := inicio + 1
	if i < len(s) && s[i] == '$' {
		return "$$", true
	}
	if i >= len(s) || !esLetraOUnder(s[i]) {
		return "", false
	}
	j := i + 1
	for j < len(s) && (esLetraOUnder(s[j]) || (s[j] >= '0' && s[j] <= '9')) {
		j++
	}
	if j < len(s) && s[j] == '$' {
		return s[inicio : j+1], true
	}
	return "", false
}

func saltarDollarQuote(s string, inicio int, etiqueta string) int {
	desde := inicio + len(etiqueta)
	resto := s[desde:]
	if idx := strings.Index(resto, etiqueta); idx >= 0 {
		return desde + idx + len(etiqueta)
	}
	return len(s)
}

func palabras(s string) []string {
	var out []string
	n := len(s)
	i := 0
	for i < n {
		if esLetraOUnder(s[i]) {
			j := i + 1
			for j < n && esCaracterIdent(s[j]) {
				j++
			}
			out = append(out, strings.ToLower(s[i:j]))
			i = j
			continue
		}
		i++
	}
	return out
}

func esLetraOUnder(c byte) bool {
	return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || c == '_'
}

func esCaracterIdent(c byte) bool {
	return esLetraOUnder(c) || (c >= '0' && c <= '9') || c == '$'
}

func isSpace(c byte) bool {
	switch c {
	case ' ', '\t', '\n', '\r', '\f', '\v':
		return true
	default:
		return false
	}
}
