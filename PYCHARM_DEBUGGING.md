# Debugging VMS Help Menu in PyCharm

The repository includes two shareable run configurations in `.run/`:

- **Debug API (breakpoints)** starts Uvicorn without auto-reload, so PyCharm can stop on breakpoints reliably.
- **Debug CLI Chat (breakpoints)** starts the interactive terminal chat through `main.py`.

## One-time setup

1. Open the repository folder in PyCharm.
2. Select the existing project interpreter: `.venv\Scripts\python.exe`.
   If it is missing, choose **Settings > Project > Python Interpreter > Add Interpreter > Existing** and select that file.
3. Install dependencies in PyCharm's Python Packages tool window, or run:

   ```powershell
   python -m pip install -r requirements.txt
   ```

4. Confirm `.env` contains `GROQ_API_KEY`. Keep this file local; never commit it.
5. Make sure Ollama is running and the configured embedding model is available. The API also needs the existing Chroma data under `data/chroma_db`.

## Start a debug session

1. Select **Debug API (breakpoints)** in the top-right run configuration menu.
2. Click the bug icon, or press `Shift+F9`.
3. Open `http://127.0.0.1:5009/` in a browser. The health check is `http://127.0.0.1:5009/api/health`.

For the interactive path, select **Debug CLI Chat (breakpoints)** and press `Shift+F9`.

## Useful breakpoint locations

- `src/api/app.py`, inside `webhook_chat`: inspect the incoming request and session history.
- `src/core/rag.py`, at `route = classify_query(question)`: see which route was selected.
- `src/core/rag.py`, at the `cached_answer = ...` block: learn when cache lookup happens.
- `src/core/rag.py`, immediately before retrieval: inspect the contextualized query and retrieved documents.
- `src/core/rag.py`, immediately before the final chain invocation: inspect the prompt payload sent to the model.

Click the left gutter beside a line to add a breakpoint. When execution pauses, use the **Debug** window to inspect variables, then press `F8` to step over, `F7` to step into, and `Shift+F8` to step out. Press `F9` to resume.

## Send a request while debugging

Use the chat page, or send a request from PowerShell:

```powershell
Invoke-RestMethod http://127.0.0.1:5009/api/webhook/chat `
  -Method Post `
  -ContentType 'application/json' `
  -Body '{"session_id":"debug-session","message":"How do I create a ticket in VMS?"}'
```

Do not enable `--reload` for a breakpoint session. Auto-reload starts a child process and can make breakpoints appear to be ignored. Use the normal Run action with `app.py` when you specifically want reload behavior.
