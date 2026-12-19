package sqlguard

import (
	"strings"
	"testing"
)

func TestValidateSelectAceptaConsultasDeLectura(t *testing.T) {
	casos := []struct {
		nombre string
		sql    string
		espera string
	}{
		{"select simple", "SELECT * FROM venta", "SELECT * FROM venta"},
		{"minúsculas y espacios", "  select 1  ", "select 1"},
		{"punto y coma final", "SELECT 1;   ", "SELECT 1"},
		{"punto y coma con comentario", "SELECT 1; -- fin", "SELECT 1"},
		{"comentario de línea", "SELECT * FROM venta -- ; DROP TABLE venta", "SELECT * FROM venta -- ; DROP TABLE venta"},
		{"comentario de bloque", "SELECT /* delete */ 1", "SELECT /* delete */ 1"},
		{"palabra reservada en cadena", "SELECT 'delete; drop' AS x", "SELECT 'delete; drop' AS x"},
		{"identificador entrecomillado", `SELECT "update" FROM t`, `SELECT "update" FROM t`},
		{"WITH", "WITH x AS (SELECT 1) SELECT * FROM x", "WITH x AS (SELECT 1) SELECT * FROM x"},
		{"dollar quote", "SELECT $$; DROP TABLE x$$ AS texto", "SELECT $$; DROP TABLE x$$ AS texto"},
		{"dollar quote con etiqueta", "SELECT $tag$update; delete$tag$", "SELECT $tag$update; delete$tag$"},
		{"cadena con punto y coma", "SELECT * FROM t WHERE x = 'a;b'", "SELECT * FROM t WHERE x = 'a;b'"},
		{"cadena E con escape", `SELECT E'it\'s; delete' AS x`, `SELECT E'it\'s; delete' AS x`},
	}
	for _, tc := range casos {
		t.Run(tc.nombre, func(t *testing.T) {
			got, err := ValidateSelect(tc.sql, 10000)
			if err != nil {
				t.Fatalf("no esperaba error: %v", err)
			}
			if got != tc.espera {
				t.Fatalf("SQL normalizado = %q, esperaba %q", got, tc.espera)
			}
		})
	}
}

func TestValidateSelectRechazaEscriturasYMultiplesSentencias(t *testing.T) {
	casos := []struct {
		nombre string
		sql    string
	}{
		{"vacía", "   "},
		{"solo comentario", "-- nada\n/* tampoco */"},
		{"INSERT", "INSERT INTO venta(total) VALUES (1)"},
		{"UPDATE", "UPDATE venta SET total = 0"},
		{"DELETE", "DELETE FROM venta"},
		{"TRUNCATE", "TRUNCATE venta"},
		{"DDL", "DROP TABLE venta"},
		{"CREATE", "CREATE TABLE x (id int)"},
		{"SET", "SET search_path = public"},
		{"EXPLAIN", "EXPLAIN SELECT * FROM venta"},
		{"VALUES", "VALUES (1)"},
		{"SELECT INTO", "SELECT * INTO nueva FROM venta"},
		{"múltiples sentencias", "SELECT 1; SELECT 2"},
		{"múltiples con escritura", "SELECT 1; DROP TABLE venta"},
		{"doble punto y coma", "SELECT 1;;"},
		{"WITH con DELETE", "WITH x AS (DELETE FROM venta RETURNING *) SELECT * FROM x"},
		{"WITH con INSERT", "WITH x AS (INSERT INTO venta VALUES (1) RETURNING *) SELECT * FROM x"},
		{"cadena estándar engaña comilla", `SELECT 'a\' ; DROP TABLE venta`},
		{"SELECT FOR UPDATE", "SELECT * FROM venta FOR UPDATE"},
	}
	for _, tc := range casos {
		t.Run(tc.nombre, func(t *testing.T) {
			if _, err := ValidateSelect(tc.sql, 10000); err == nil {
				t.Fatalf("esperaba rechazo para %q", tc.sql)
			}
		})
	}
}

func TestValidateSelectLimiteDeTamano(t *testing.T) {
	if _, err := ValidateSelect("SELECT 1", 5); err == nil {
		t.Fatal("esperaba error por tamaño máximo")
	}
	if _, err := ValidateSelect("SELECT 1", 100); err != nil {
		t.Fatalf("no esperaba error: %v", err)
	}
}

func TestValidateSelectDevuelveMensajeUtil(t *testing.T) {
	_, err := ValidateSelect("DELETE FROM venta", 1000)
	if err == nil {
		t.Fatal("esperaba error")
	}
	if !strings.Contains(err.Error(), "solo se permiten consultas SELECT") {
		t.Fatalf("mensaje inesperado: %v", err)
	}
}
