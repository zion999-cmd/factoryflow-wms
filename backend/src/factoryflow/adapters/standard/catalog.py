"""生成可分发的独立 2020-12 协议文件。"""
import json
from pathlib import Path

from .mapping import CONFIG, TEMPLATES
from .schema import ENVELOPE, SCHEMAS, VERSION


def catalog():
    schemas = {"envelope": ENVELOPE, "mapping": CONFIG}
    schemas.update({kind+"."+action: schema for kind, actions in SCHEMAS.items()
                    for action, schema in actions.items()})
    from .results import schema as result_schema
    schemas.update({kind+".result": result_schema(kind) for kind in SCHEMAS})
    return {key+".schema.json": {"$schema": "https://json-schema.org/draft/2020-12/schema",
                                "$id": f"urn:factoryflow:{VERSION}:{key}", **value}
            for key, value in schemas.items()} | {"templates.json": TEMPLATES}


def publish(directory):
    directory.mkdir(parents=True, exist_ok=True)
    for name, data in catalog().items():
        (directory/name).write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    publish(Path("docs/contracts/integration")/VERSION)
