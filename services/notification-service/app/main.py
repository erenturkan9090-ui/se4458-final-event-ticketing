from fastapi import FastAPI

app = FastAPI(title="notification-service", version="1.0.0")


@app.get("/health")
def health():
    return {"status": "ok", "service": "notification-service"}
