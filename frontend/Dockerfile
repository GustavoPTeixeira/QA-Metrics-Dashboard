# Imagem de produção: build do Next em um estágio, só o necessário para o "next start" no final.
# Para desenvolvimento com hot reload, use "npm run dev" fora do Docker.

# 1) Dependências, inclusive as de desenvolvimento (TypeScript e Tailwind são usados no build)
FROM node:22-alpine AS deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci

# 2) Build de produção
FROM node:22-alpine AS build
WORKDIR /app
COPY --from=deps /app/node_modules ./node_modules
COPY . .
# URL da API usada pelo navegador. Variáveis NEXT_PUBLIC_ são gravadas no JavaScript
# durante o build: mudar depois exige um novo build da imagem.
ARG NEXT_PUBLIC_API_URL=http://localhost:8000
ENV NEXT_PUBLIC_API_URL=$NEXT_PUBLIC_API_URL
ENV NEXT_TELEMETRY_DISABLED=1
RUN npm run build && npm prune --omit=dev

# 3) Execução
FROM node:22-alpine AS run
WORKDIR /app
ENV NODE_ENV=production
ENV NEXT_TELEMETRY_DISABLED=1
COPY --from=build /app/package.json ./
COPY --from=build /app/next.config.ts ./
COPY --from=build /app/node_modules ./node_modules
COPY --from=build /app/public ./public
# O servidor escreve em .next/cache: a pasta precisa ser do usuário que roda o processo
COPY --from=build --chown=node:node /app/.next ./.next
USER node
EXPOSE 3000
# BACKEND_URL e INGEST_API_KEY são lidas em tempo de execução (proxy /api/backend)
CMD ["node_modules/.bin/next", "start", "-p", "3000"]
