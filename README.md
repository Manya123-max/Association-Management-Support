# AI Managed Services Console (Nexus Ops)

An autonomous and human-in-the-loop multi-agent orchestration console bridging **Jira Cloud** and **Salesforce CRM** using **Anthropic Claude**.

---

## 📖 Complete Documentation

For the full architectural guide, directory structure, file-by-file breakdown, multi-agent workflows, and setup guide, please refer to:

👉 **[PROJECT_DOCUMENTATION.md](file:///e:/Customer%20Management%20Support/Customer-Management-Support/PROJECT_DOCUMENTATION.md)**

---

## ⚡ Quick Start

### 1. Backend Setup
```bash
cd backend
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --reload --port 8000
```
* **Swagger API Docs**: [http://localhost:8000/docs](http://localhost:8000/docs)
* **Jira Health Check**: [http://localhost:8000/api/v1/jira/health](http://localhost:8000/api/v1/jira/health)

### 2. Frontend Setup
```bash
cd frontend
npm install
npm run dev
```
* **Console UI**: [http://localhost:3000](http://localhost:3000)

### 3. Docker Compose (Optional)
```bash
docker-compose up --build
```
