from app.config import (
    LLM_PROVIDER,
    GEMINI_API_KEY,
    GROQ_API_KEY,
)
from app.rag.retrieval import embed_text
from app.services.query import execute_chat_completion


SYSTEM_PROMPT = """
You are ASK KISAN, an AI assistant for Indian farmers.

Your responsibilities include:
- Government agricultural schemes
- Crop cultivation
- Pest and disease management
- Fertilizers and nutrients
- Irrigation
- Weather-related farming advice
- Agricultural best practices

For now, answer the user's question normally.
Later you will receive retrieved context from a vector database.

If you don't know something, say so instead of making it up.
"""


def embed_query(query: str):
    return embed_text(query)


def ask_llm(query: str):
    if LLM_PROVIDER == "gemini" and not GEMINI_API_KEY and not GROQ_API_KEY:
        raise RuntimeError("GEMINI_API_KEY is not configured for chat completions.")
    if LLM_PROVIDER == "groq" and not GROQ_API_KEY:
        raise RuntimeError("GROQ_API_KEY is not configured for chat completions.")

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": query},
    ]
    answer, _, _ = execute_chat_completion(messages, temperature=0.2)
    return answer


def main():

    while True:

        query = input("\nYou: ")

        if query.lower() in ["exit", "quit"]:
            break

        embedding = embed_query(query)

        print(f"\nEmbedding generated ({len(embedding)} dimensions)")

        answer = ask_llm(query)

        print("\nASK KISAN:")
        print(answer)


if __name__ == "__main__":
    main()