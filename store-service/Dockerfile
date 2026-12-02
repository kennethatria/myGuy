FROM golang:1.26-alpine AS builder

WORKDIR /app

# Copy go mod files and download dependencies
COPY go.mod go.sum ./
RUN go mod download

# Copy source code
COPY . .

# Build the application
RUN CGO_ENABLED=0 GOOS=linux go build -o main cmd/api/main.go

# Final stage
FROM alpine:3.24

# Run as an unprivileged user, so code execution in the app isn't root
RUN apk --no-cache add ca-certificates && adduser -D -u 10001 app

WORKDIR /app

# Copy the binary from builder (owned by root: the app can't rewrite it)
COPY --from=builder /app/main .

# Uploads are the only thing the app writes.  A new store-uploads volume
# takes this ownership; deploy.yml hands an existing one to uid 10001.
RUN mkdir -p /app/uploads/store && chown -R app:app /app/uploads

USER app

# Expose port
EXPOSE 8081

CMD ["./main"]
