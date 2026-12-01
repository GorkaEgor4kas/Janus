import json

def _parse_json_object(response: str, component: str) -> dict[str, object]:
        try:
            parsed = json.loads(response)
        except json.JSONDecodeError as error:
            raise ValueError(f"{component.capitalize()} returned invalid JSON.") from error
        if not isinstance(parsed, dict):
            raise ValueError(f"{component.capitalize()} response must be a JSON object.")
        return parsed