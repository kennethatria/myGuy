FROM golang:1.26-alpine

WORKDIR /app

# Copy go mod files and download dependencies
COPY go.mod go.sum ./
RUN go mod download

# Copy the source code
COPY . .

# Build the application
RUN CGO_ENABLED=0 GOOS=linux go build -o main ./cmd/api

# Use a smaller image for running
FROM alpine:3.24

# Run as an unprivileged user, so code execution in the app isn't root
RUN adduser -D -u 10001 app

WORKDIR /app

# Copy the binary from builder (owned by root: the app can't rewrite it)
COPY --from=0 /app/main .

USER app

# Expose the application port
EXPOSE 8080

# Run the binary
CMD ["./main"]
