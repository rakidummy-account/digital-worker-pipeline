#local test
from src.orchestrator import run_orchestrator

if __name__ == "__main__":
    result = run_orchestrator(
        "create an ec2 t3 micro instance in region ap-south-1 with linux ami and create key-pair also for the same",
        session_id="123456789123"
    )

    print("\n=== RESULT ===")
    print(result)