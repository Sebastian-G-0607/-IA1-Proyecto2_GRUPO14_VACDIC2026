# Manual de usuario

Este manual explica cómo usar Robotín y las tareas operativas principales del sistema.

## 1. Inicio de sesión por rol

El sistema cuenta con tres roles de aplicación almacenados en `farmacia.usuario_app`:

| Rol | Usuario(s) de prueba | Contraseña | Alcance principal |
| :--- | :--- | :--- | :--- |
| `cliente` | `cliente15`, `cliente27` | `Cliente2026!` | Catálogo público, consultas médicas/soporte, sus propias citas y recomendaciones. |
| `farmaceutico` | `farm.zona1`, `farm.zona10` | `Farmacia2026!` | Inventario y ventas de su sucursal, citas de la farmacia, soporte y medicina. |
| `gerente` | `gerente` | `Gerente2026!` | Reportes globales, inventario y ventas de todas las sucursales, abandono y reglas. |

**Pasos para iniciar sesión:**
1. Abre la interfaz web de Robotín.
2. Ingresa el usuario y la contraseña correspondientes al rol.
3. Verifica en la barra superior que el rol activo coincida con el esperado.
### Inicio de Sesión de Robotin
![](/img/ini.png)

### Dentro de un rol de Cliente
![](/img/dentro.png)


## 2. Qué puede pedir cada rol

- **Cliente:**
  - *"¿Qué antigripales o analgésicos tienen disponibles en el catálogo?"*
  - *"¿Cuál es el precio exacto del ibuprofeno en presentación de caja?"*
  - *"¿Cuál es la política de devoluciones y qué formas de pago aceptan?"*
  - *"¿Qué otros productos suele comprar la gente junto con vitamina C?"*
  - *"Muéstrame los 5 productos más baratos disponibles en el catálogo público."*
  - *"Agéndame una cita de vacunación en la sucursal Zona 10 para mañana a las 10:00."*
- **Farmacéutico:**
  - *"Paciente de 35 años, 70 kg, sin embarazo, alérgico a la penicilina, sin medicamentos actuales, presenta fiebre, tos y dolor de cuerpo. ¿Cuál es el diagnóstico probable?"*
  - *"¿Existe alguna interacción entre warfarina y aspirina?"*
  - *"Paciente de 30 años con fiebre y dolor de cuerpo, alérgica a la penicilina, ¿qué le doy y hay en la sucursal Zona 10? Si no hay, dame una alternativa disponible."*
  - *"Muéstrame los 10 productos con menos existencias en mi sucursal."*
  - *"Muéstrame la agenda de citas de hoy en mi sucursal."*
- **Gerente:**
  - *"Evalúa el número óptimo de clusters entre k=2 y k=8 con codo y silueta."*
  - *"¿Cuál es la probabilidad de abandono del cliente 12 y qué variables pesan más?"*
  - *"Dame los 10 clientes con mayor riesgo de abandono."*
  - *"¿Cuáles son las 5 sucursales con mayores ventas totales?"*
  - *"Reindexa el catálogo de productos y dime cuántos documentos y fragmentos quedaron."*
  - *"Muéstrame la agenda de citas de hoy en la sucursal Zona 10 y en la sucursal Zona 14."*

![](/img/consultCliente.png)

## 3. Cómo agendar una cita

1. Inicia sesión como `cliente` (ej. `cliente15`).
2. Escribe en el chat: *"Quiero agendar una cita de [servicio] para el [fecha] a las [hora] en [sucursal]"*.
3. Robotín consultará disponibilidad en `citas-mcp` y te mostrará los datos de la cita (servicio, fecha, hora y sucursal).
4. Confirma explícitamente la creación de la cita cuando Robotín te pida confirmación.
5. La cita queda registrada en PostgreSQL y sincronizada en Google Calendar.

![](/img/agendarP1.png)
![](/img/agendarP2.png)


## 4. Cómo reindexar el catálogo en Soporte (RAG)

Cuando se actualizan documentos de políticas o el catálogo de soporte, ejecuta el script de indexación en `soporte-mcp` para regenerar los embeddings en `pgvector`:

```bash
cd soporte-mcp
# Asegúrate de tener configurado .env con la conexión a PostgreSQL y la clave de embeddings
python -m src.ingest
```

## 5. Cómo correr el pipeline de ML contra una base nueva

Para entrenar y publicar los modelos (pronóstico, abandono en ONNX y reglas de asociación) contra otra base de datos (por ejemplo, la del tutor):

```bash
cd ml-pipeline
DATABASE_URL="postgresql://usuario:clave@host:5432/nombre_bd" \
  .venv/bin/python run_pipeline.py --fecha-corte 2026-11-30
```

Al finalizar, el pipeline actualiza `models/manifest.json` y los artefactos en `models/abandono/` y `models/reglas/`, que `marketing-mcp` recarga automáticamente sin reiniciar.

![](/img/mfJSON.png)