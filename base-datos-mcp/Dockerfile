FROM golang:1.25-alpine AS builder

WORKDIR /src

COPY go.mod go.sum ./
RUN go mod download

COPY cmd ./cmd
COPY internal ./internal

RUN CGO_ENABLED=0 GOOS=linux go build -trimpath -ldflags="-s -w" -o /out/base-datos-mcp ./cmd/base-datos-mcp

FROM alpine:3.20

RUN apk add --no-cache ca-certificates wget

WORKDIR /app

COPY --from=builder /out/base-datos-mcp /usr/local/bin/base-datos-mcp

ENV HOST=0.0.0.0 \
    PORT=8004 \
    MCP_PATH=/mcp \
    JWT_PUBLIC_KEY_PATH=/app/secrets/jwt_public.pem

EXPOSE 8004

HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
    CMD wget -qO- http://127.0.0.1:8004/health || exit 1

ENTRYPOINT ["base-datos-mcp"]
