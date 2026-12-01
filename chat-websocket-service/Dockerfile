FROM node:22-alpine

WORKDIR /app

# Copy package files
COPY package*.json ./

# Install dependencies
RUN npm install --omit=dev

# Copy source code (entrypoint included).  Everything stays owned by root,
# so code execution in the app can't rewrite the app.
COPY . .
RUN chmod +x /app/docker-entrypoint.sh

# The node image's unprivileged user (uid 1000)
USER node

# Expose port
EXPOSE 8082

# Start the server with migrations
CMD ["/app/docker-entrypoint.sh"]
