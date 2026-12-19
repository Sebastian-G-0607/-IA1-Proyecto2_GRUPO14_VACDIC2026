# Scripts de inicialización de la base de la farmacia

Coloque aquí el script de esquema que entregue el tutor (por ejemplo
`00-esquema.sql`). PostgreSQL lo ejecutará, en orden alfabético, antes de
`roles.sql` y del script que asigna las contraseñas de los roles.

Si solo quiere probar el servidor con el esquema ficticio de `tests/`, use la
superposición de desarrollo:

```bash
docker compose -f docker-compose.yml -f docker-compose.referencia.yml up -d
```

No mezcle el esquema de práctica con la base de calificación: cuando reciba la
base nueva, cree un volumen limpio y cargue el script del tutor.
