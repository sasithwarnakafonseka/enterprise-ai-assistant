.PHONY: install docs-gen ingest api ui mcp test up
install:   ; pip install -r requirements.txt
docs-gen:  ; python scripts/generate_documents.py
ingest:    ; python scripts/ingest.py
api:       ; uvicorn app.main:app --reload --port 8000
ui:        ; streamlit run ui/streamlit_app.py
mcp:       ; python -m app.mcp_server.server --http
test:      ; pytest -q
up:        ; docker compose up --build
