FROM golang:1.25-alpine AS builder

WORKDIR /src

COPY go.mod go.sum ./
RUN go mod download

COPY cmd ./cmd
COPY internal ./internal

RUN CGO_ENABLED=0 GOOS=linux go build -trimpath -ldflags="-s -w" -o /out/soporte-mcp ./cmd/soporte-mcp

FROM alpine:3.20

RUN apk add --no-cache ca-certificates wget

WORKDIR /app

COPY --from=builder /out/soporte-mcp /usr/local/bin/soporte-mcp
COPY docs ./docs
RUN mkdir -p /app/data

ENV HOST=0.0.0.0 \
    PORT=8002 \
    SOPORTE_DOCS_DIR=/app/docs \
    SOPORTE_INDEX_PATH=/app/data/index.json

EXPOSE 8002

HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
    CMD wget -qO- http://127.0.0.1:8002/health || exit 1

ENTRYPOINT ["soporte-mcp"]
CMD ["serve"]
