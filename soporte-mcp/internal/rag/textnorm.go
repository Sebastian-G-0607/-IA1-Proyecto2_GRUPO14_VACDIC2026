package rag

import (
	"strings"
	"unicode"

	"golang.org/x/text/unicode/norm"
)

// NormalizeText convierte texto a minúsculas ASCII sin tildes ni puntuación extra.
func NormalizeText(s string) string {
	decomposed := norm.NFD.String(strings.ToLower(strings.TrimSpace(s)))
	var b strings.Builder
	b.Grow(len(decomposed))
	lastSpace := true
	for _, r := range decomposed {
		if unicode.Is(unicode.Mn, r) {
			continue
		}
		if unicode.IsLetter(r) || unicode.IsDigit(r) {
			b.WriteRune(r)
			lastSpace = false
		} else if !lastSpace {
			b.WriteByte(' ')
			lastSpace = true
		}
	}
	return strings.TrimSpace(b.String())
}

// Tokenize divide texto normalizado en palabras clave filtrando conectores cortos.
func Tokenize(s string) []string {
	normStr := NormalizeText(s)
	if normStr == "" {
		return nil
	}
	raw := strings.Fields(normStr)
	stop := map[string]struct{}{
		"de": {}, "la": {}, "el": {}, "los": {}, "las": {},
		"en": {}, "y": {}, "o": {}, "a": {}, "un": {}, "una": {},
		"para": {}, "por": {}, "con": {}, "sin": {}, "que": {},
		"cual": {}, "cuanto": {}, "cuesta": {}, "vale": {}, "precio": {},
		"hay": {}, "tienen": {}, "se": {}, "su": {}, "sus": {},
	}
	tokens := make([]string, 0, len(raw))
	for _, tok := range raw {
		if _, skip := stop[tok]; skip {
			continue
		}
		tokens = append(tokens, tok)
	}
	return tokens
}
