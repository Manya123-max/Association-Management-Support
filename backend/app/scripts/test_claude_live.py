import asyncio
import anthropic
from app.config import settings

async def test_claude():
    print(f"API Key present: {bool(settings.anthropic_api_key)}")
    print(f"API Key preview: {settings.anthropic_api_key[:15]}...{settings.anthropic_api_key[-5:] if settings.anthropic_api_key else ''}")
    print(f"Configured Model: {settings.anthropic_model}")
    
    client = anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)
    
    models_to_test = [
        settings.anthropic_model,
        "claude-3-5-sonnet-20241022",
        "claude-3-5-haiku-20241022",
        "claude-3-haiku-20240307",
        "claude-3-sonnet-20240229",
        "claude-3-opus-20240229",
        "claude-3-7-sonnet-20250219"
    ]
    
    for model in models_to_test:
        print(f"\nTesting model: '{model}'...")
        try:
            response = await client.messages.create(
                model=model,
                max_tokens=20,
                messages=[{"role": "user", "content": "Respond with: API_ONLINE"}]
            )
            print(f"  --> SUCCESS! Response: {[b.text for b in response.content if hasattr(b, 'text')]}")
            return
        except anthropic.APIStatusError as e:
            print(f"  --> Anthropic APIStatusError {e.status_code}: {e.message}")
        except Exception as e:
            print(f"  --> Exception: {type(e).__name__}: {e}")

if __name__ == "__main__":
    asyncio.run(test_claude())
