# backend/test_guide.py
from agents.guide import ask_guide

if __name__ == "__main__":
    result = ask_guide("My credit score is low, what should I do?")
    print("\n--- Guide's response ---")
    print(result["reply"])
    print("\n--- Context used ---")
    print(result["context_used"])