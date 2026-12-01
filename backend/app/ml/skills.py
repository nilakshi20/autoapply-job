"""Skill taxonomy: canonical name -> aliases, and extraction from text.

Matching is on whole words/phrases (case-insensitive), so "Go" doesn't fire
on "good" and "R" isn't matched at all (too ambiguous). Extend freely.
"""
import re
from functools import lru_cache

SKILLS: dict[str, list[str]] = {
    # Languages
    "Python": ["python", "python3"],
    "Java": ["java"],
    "JavaScript": ["javascript", "js", "es6"],
    "TypeScript": ["typescript", "ts"],
    "Go": ["golang", "go lang"],
    "C++": ["c++", "cpp"],
    "C#": ["c#", "csharp", ".net", "dotnet"],
    "Rust": ["rust"],
    "Scala": ["scala"],
    "Kotlin": ["kotlin"],
    "Ruby": ["ruby", "rails", "ruby on rails"],
    "PHP": ["php", "laravel"],
    "SQL": ["sql"],
    "Bash": ["bash", "shell scripting"],
    # Python web / backend
    "FastAPI": ["fastapi", "fast api"],
    "Django": ["django"],
    "Flask": ["flask"],
    "SQLAlchemy": ["sqlalchemy"],
    "Celery": ["celery"],
    "REST APIs": ["rest api", "rest apis", "restful", "rest"],
    "GraphQL": ["graphql"],
    "gRPC": ["grpc"],
    "Microservices": ["microservices", "microservice"],
    "Pydantic": ["pydantic"],
    "Node.js": ["node.js", "nodejs", "node js", "express.js", "expressjs"],
    "Spring Boot": ["spring boot", "spring"],
    # Frontend
    "React.js": ["react", "react.js", "reactjs"],
    "Next.js": ["next.js", "nextjs"],
    "Angular": ["angular"],
    "Vue.js": ["vue", "vue.js", "vuejs"],
    "HTML/CSS": ["html", "css", "tailwind"],
    # Data / ML
    "Machine Learning": ["machine learning", "ml"],
    "Deep Learning": ["deep learning"],
    "Scikit-learn": ["scikit-learn", "scikit learn", "sklearn"],
    "PyTorch": ["pytorch", "torch"],
    "TensorFlow": ["tensorflow", "keras"],
    "XGBoost": ["xgboost", "lightgbm", "catboost"],
    "NLP": ["nlp", "natural language processing"],
    "Computer Vision": ["computer vision", "opencv"],
    "Pandas": ["pandas"],
    "NumPy": ["numpy"],
    "Spark": ["spark", "pyspark", "apache spark"],
    "Airflow": ["airflow"],
    "MLOps": ["mlops", "mlflow", "kubeflow"],
    "Statistics": ["statistics", "statistical"],
    # GenAI
    "LLMs": ["llm", "llms", "large language model", "large language models", "gpt",
             "generative ai", "genai", "gen ai"],
    "RAG": ["rag", "retrieval augmented generation", "retrieval-augmented generation"],
    "AI Agents": ["ai agents", "ai agent", "agentic", "agentic ai", "autonomous agents",
                  "multi-agent", "multi agent"],
    "LangChain": ["langchain"],
    "LangGraph": ["langgraph"],
    "LlamaIndex": ["llamaindex", "llama index"],
    "MCP": ["mcp", "model context protocol"],
    "OpenAI API": ["openai", "openai api", "chatgpt api"],
    "Gemini API": ["gemini", "gemini api", "vertex ai"],
    "Anthropic API": ["anthropic", "claude api"],
    "Hugging Face": ["hugging face", "huggingface", "transformers"],
    "Prompt Engineering": ["prompt engineering", "prompting"],
    "Fine-tuning": ["fine-tuning", "fine tuning", "finetuning", "lora", "peft"],
    "Embeddings": ["embeddings", "embedding", "sentence transformers", "sentence-transformers"],
    "Vector Databases": ["vector database", "vector databases", "vector db", "vector store",
                         "pinecone", "weaviate", "qdrant", "chroma", "chromadb", "milvus",
                         "pgvector"],
    "FAISS": ["faiss"],
    # Databases
    "PostgreSQL": ["postgresql", "postgres", "psql"],
    "MySQL": ["mysql", "mariadb"],
    "MongoDB": ["mongodb", "mongo"],
    "Redis": ["redis"],
    "Elasticsearch": ["elasticsearch", "elastic search", "opensearch"],
    "Kafka": ["kafka"],
    "RabbitMQ": ["rabbitmq"],
    "DynamoDB": ["dynamodb"],
    # Cloud / DevOps
    "AWS": ["aws", "amazon web services", "ec2", "s3", "lambda", "sagemaker"],
    "GCP": ["gcp", "google cloud"],
    "Azure": ["azure"],
    "Docker": ["docker", "containerization", "containers"],
    "Kubernetes": ["kubernetes", "k8s", "eks", "gke"],
    "Terraform": ["terraform"],
    "CI/CD": ["ci/cd", "ci cd", "github actions", "jenkins", "gitlab ci"],
    "Linux": ["linux", "unix"],
    "Git": ["git", "github", "gitlab"],
    # Testing / practices
    "Testing": ["pytest", "unit testing", "unit tests", "tdd", "test automation"],
    "System Design": ["system design", "distributed systems", "scalable systems"],
}


_ALIAS_TO_CANONICAL = {a.lower(): c for c, aliases in SKILLS.items() for a in aliases + [c]}


@lru_cache(maxsize=1)
def _compiled() -> re.Pattern:
    """One combined pattern (single pass over the text). Longest aliases first so
    "machine learning" wins over "ml"-style partials; boundaries also work for
    aliases that start/end with symbols (c++, .net, c#)."""
    aliases = sorted(_ALIAS_TO_CANONICAL, key=len, reverse=True)
    return re.compile(r"(?<![\w+#.])(" + "|".join(map(re.escape, aliases)) + r")(?![\w+#])",
                      re.I)


def extract_skills(text: str | None) -> set[str]:
    """Canonical skills mentioned anywhere in the text."""
    if not text:
        return set()
    return {_ALIAS_TO_CANONICAL[m.group(1).lower()] for m in _compiled().finditer(text)}


def canonicalize(skills: list[str]) -> set[str]:
    """Map user-entered skills ("postgres", "React") to canonical names.
    Unknown skills are kept as typed, so nothing you list is lost."""
    out = set()
    for s in skills:
        key = s.strip().lower()
        if not key:
            continue
        out.add(_ALIAS_TO_CANONICAL.get(key) or next(iter(extract_skills(s)), s.strip()))
    return out
