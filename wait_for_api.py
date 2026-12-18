"""Wait for the local API before launching the Windows walkthrough."""
import time
import requests

if __name__ == "__main__":
    with requests.Session() as client:
        client.trust_env = False
        for _ in range(60):
            try:
                response = client.get("http://127.0.0.1:8000/health", timeout=1)
                if response.ok and response.json().get("app_name") == "LeadPilot AI":
                    break
            except (ValueError, requests.RequestException):
                pass
            time.sleep(1)
        else:
            raise SystemExit("API did not start. Check port 8000 and the API window.")
