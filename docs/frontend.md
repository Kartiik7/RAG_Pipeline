# Frontend development

The Vite development server proxies same-origin `/api` requests to the local API. Start the API from `backend` with the Windows-compatible event loop:

```powershell
Set-Location backend
uv run uvicorn --factory --app-dir src rag_platform.main:create_default_app --host 127.0.0.1 --port 8000 --no-access-log --loop asyncio:SelectorEventLoop
```

Then start the frontend from `frontend` with `npm run dev`. For the full setup and troubleshooting steps, see [Development Guide](development.md).
