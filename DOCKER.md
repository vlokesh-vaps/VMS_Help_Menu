## Docker deployment

Build and start the application with:

```powershell
docker compose up -d --build
```

For a clean rebuild without Docker layer cache:

```powershell
docker compose build --no-cache
docker compose up -d
```

The API is available at `http://localhost:5009`; the chat UI is served at `/` and
`/aichat/`. The internal AI Control Center is at `http://localhost:5009/admin`.
Port `5008` remains reserved for an HTTPS reverse proxy. Proxy requests to port `5009`
without rewriting the request path and forward `X-Forwarded-For`, `X-Forwarded-Proto`,
and `X-Forwarded-Host`.

Set these values in `.env`; Compose passes them to the API but `.dockerignore` prevents
`.env` from being copied into the image:

```dotenv
GROQ_API_KEY=your-secret-key
ADMIN_USERNAME=vmschat
ADMIN_PASSWORD=change-this-before-production
ADMIN_COOKIE_SECURE=false
```

Use `ADMIN_COOKIE_SECURE=true` when the application is served behind HTTPS. Admin login
sessions expire five minutes after login. The `data/` bind mount persists the vector store,
cache, logs, admin configuration, and knowledge-base source metadata across container
recreation. The canonical `KB_PDF/` directory is mounted read-only into both application
containers. Existing canonical PDF metadata recorded with a path from another operating
system is updated to the container's PDF path automatically.

The API container intentionally runs one Uvicorn worker so runtime Control Center changes
and in-memory chat sessions are consistent. Scale behind a shared session/configuration
service only after adding those shared-state guarantees.
