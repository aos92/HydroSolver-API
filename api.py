# FILE: /home/asep/myApps/api.py
from flask import Flask, request, jsonify
from flasgger import Swagger
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from jsonschema import validate as jsonschema_validate, ValidationError as JsonSchemaValidationError
import numpy as np
import traceback

# hydrosolver modules
from hydrosolver.solution import Solution
from hydrosolver.composition import Composition, nutrients_stencil
from hydrosolver.optimization import optimize
from hydrosolver import database
from hydrosolver.utils import load_file

app = Flask(__name__)

# ==========================================================
# Swagger / Flasgger: template + definitions (models jelas)
# ==========================================================
swagger_template = {
    "swagger": "2.0",
    "info": {
        "title": "HydroSolver API",
        "description": "API untuk perhitungan dan optimasi larutan nutrisi hidroponik",
        "version": "1.0.0"
    },
    "basePath": "/",
    "definitions": {
        "ComponentItem": {
            "type": "object",
            "required": ["db", "name"],
            "properties": {
                "db": {"type": "string", "example": "pure", "description": "Nama modul database (contoh: pure, compo)"},
                "name": {"type": "string", "example": "Potassium nitrate", "description": "Nama komposisi dalam database"},
                "amount": {"type": "number", "example": 0.15, "description": "Mass (kg) dari komponen (opsional untuk optimasi)"}
            },
            "additionalProperties": False
        },
        "SolutionCreate": {
            "type": "object",
            "required": ["mass", "components"],
            "properties": {
                "mass": {"type": "number", "example": 150, "description": "Total massa larutan (kg)"},
                "water": {"type": "string", "example": "RO water", "description": "Nama komposisi air (opsional)"},
                "components": {
                    "type": "array",
                    "items": {"$ref": "#/definitions/ComponentItem"},
                    "description": "Daftar komponen yang dilarutkan (tanpa air)"
                }
            },
            "additionalProperties": False
        },
        "TargetRef": {
            "type": "object",
            "required": ["db", "name"],
            "properties": {
                "db": {"type": "string", "example": "howard_resh"},
                "name": {"type": "string", "example": "Resh composition for peppers"}
            },
            "additionalProperties": False
        },
        "OptimizeRequest": {
            "type": "object",
            "required": ["mass", "components", "target"],
            "properties": {
                "mass": {"type": "number", "example": 150},
                "water": {"type": "string", "example": "RO water"},
                "components": {"type": "array", "items": {"$ref": "#/definitions/ComponentItem"}},
                "target": {"$ref": "#/definitions/TargetRef"},
                "weights": {
                    "type": "array",
                    "items": {"type": "number"},
                    "description": "Optional weights untuk WLS objective (length harus sama dengan nutrients_stencil)"
                }
            },
            "additionalProperties": False
        },
        "OptimizeCustomRequest": {
            "type": "object",
            "required": ["mass", "components", "target_vector"],
            "properties": {
                "mass": {"type": "number", "example": 100},
                "components": {"type": "array", "items": {"$ref": "#/definitions/ComponentItem"}},
                "target_vector": {
                    "type": "array",
                    "items": {"type": "number"},
                    "description": "Vektor target manual (panjang == jumlah nutrien stencil)",
                    "example": [0.00019, 0.000018, 0.00004, 0.00034, 0.00005, 0.00017, 0.00006, 0.000005, 0, 0, 0, 0, 0]
                }
            },
            "additionalProperties": False
        },
        "LoadYamlRequest": {
            "type": "object",
            "required": ["path"],
            "properties": {
                "path": {"type": "string", "example": "/home/user/custom.yaml", "description": "Path file yaml yang ingin dimuat (read-only)"}
            },
            "additionalProperties": False
        },
        "SolutionResponse": {
            "type": "object",
            "properties": {
                "mass_total": {"type": "number"},
                "formulation": {"type": "array", "items": {"type": "number"}},
                "compositions": {"type": "array", "items": {"type": "string"}},
                "resulting_composition": {"type": "object"}
            }
        }
    }
}

swagger_config = {
    "headers": [],
    "specs": [
        {
            "endpoint": "apispec_1",
            "route": "/apispec_1.json",
            "rule_filter": lambda rule: True,
            "model_filter": lambda tag: True,
        }
    ],
    "static_url_path": "/flasgger_static",
    "swagger_ui": True,
    "specs_route": "/docs/"
}

swagger = Swagger(app, template=swagger_template, config=swagger_config)

# ==========================================================
# Rate limiter (sesuai dokumentasi flask-limiter)
# - memory:// untuk dev only
# ==========================================================
limiter = Limiter(
    key_func=get_remote_address,
    app=app,
    default_limits=["200 per day", "50 per hour"],
    storage_uri="memory://"
)

# exempt endpoint docs & static assets dari rate limit agar UI tidak terblokir
# (terkadang nama view_functions diciptakan setelah Swagger diinit; lakukan best-effort)
for name, view in list(app.view_functions.items()):
    if name.startswith("flasgger") or name.startswith("swagger") or name in ("apispec_1", "flasgger_static"):
        try:
            limiter.exempt(view)
        except Exception:
            pass

# ==========================================================
# JSON Schemas (server-side validation, tetap terpisah dari swagger defs)
# ==========================================================
schema_solution = {
    "type": "object",
    "required": ["mass", "components"],
    "properties": {
        "mass": {"type": "number", "minimum": 0},
        "water": {"type": "string"},
        "components": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": ["db", "name"],
                "properties": {
                    "db": {"type": "string"},
                    "name": {"type": "string"},
                    "amount": {"type": "number", "minimum": 0}
                },
                "additionalProperties": False
            }
        }
    },
    "additionalProperties": False
}

schema_optimize = {
    "type": "object",
    "required": ["mass", "components", "target"],
    "properties": {
        "mass": {"type": "number", "minimum": 0},
        "water": {"type": "string"},
        "components": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": ["db", "name"],
                "properties": {"db": {"type": "string"}, "name": {"type": "string"}},
                "additionalProperties": False
            }
        },
        "target": {
            "type": "object",
            "required": ["db", "name"],
            "properties": {"db": {"type": "string"}, "name": {"type": "string"}},
            "additionalProperties": False
        },
        "weights": {
            "type": "array",
            "items": {"type": "number"},
            "minItems": len(nutrients_stencil),
            "maxItems": len(nutrients_stencil)
        }
    },
    "additionalProperties": False
}

schema_optimize_custom = {
    "type": "object",
    "required": ["mass", "components", "target_vector"],
    "properties": {
        "mass": {"type": "number", "minimum": 0},
        "components": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": ["db", "name"],
                "properties": {"db": {"type": "string"}, "name": {"type": "string"}},
                "additionalProperties": False
            }
        },
        "target_vector": {
            "type": "array",
            "items": {"type": "number"},
            "minItems": len(nutrients_stencil),
            "maxItems": len(nutrients_stencil)
        }
    },
    "additionalProperties": False
}

schema_load_yaml = {
    "type": "object",
    "required": ["path"],
    "properties": {"path": {"type": "string"}},
    "additionalProperties": False
}

# ==========================================================
# Helpers & error handlers
# ==========================================================
def get_database_dict():
    db = {}
    for name in dir(database):
        if not name.startswith("_"):
            value = getattr(database, name)
            if isinstance(value, dict):
                db[name] = list(value.keys())
    return db

def get_db_module(db_name):
    if not hasattr(database, db_name):
        raise KeyError(f"Database '{db_name}' not found")
    module_dict = getattr(database, db_name)
    if not isinstance(module_dict, dict):
        raise KeyError(f"Database '{db_name}' is not valid")
    return module_dict

def validate_schema(payload, schema):
    try:
        jsonschema_validate(instance=payload, schema=schema)
    except JsonSchemaValidationError:
        # biarkan error dilempar agar masuk ke errorhandler
        raise

@app.errorhandler(JsonSchemaValidationError)
def handle_validation_error(e):
    msg = getattr(e, "message", None) or str(e)
    return jsonify({"error": "Invalid request", "message": msg}), 400

@app.errorhandler(KeyError)
def handle_key_error(e):
    return jsonify({"error": "Not found", "message": str(e)}), 404

@app.errorhandler(Exception)
def handle_exception(e):
    tb = traceback.format_exc()
    return jsonify({"error": "Internal server error", "message": str(e), "trace": tb}), 500

# ==========================================================
# Endpoints (docstrings refer to definitions via $ref so Models tampil rapi)
# ==========================================================
@app.route("/", methods=["GET"])
@limiter.limit("200/minute")
def health():
    """
    Health Check
    ---
    tags:
      - System
    responses:
      200:
        description: "API status OK"
        schema:
          type: object
          properties:
            status:
              type: string
              example: HydroSolver API running
    """
    return jsonify({"status": "HydroSolver API running"})

@app.route("/database", methods=["GET"])
@limiter.limit("60/minute")
def list_database():
    """
    List available databases
    ---
    tags:
      - Database
    responses:
      200:
        description: "Dictionary of available database modules and their keys"
        schema:
          type: object
    """
    return jsonify(get_database_dict())

@app.route("/composition/<db>/<name>", methods=["GET"])
@limiter.limit("120/minute")
def get_composition(db, name):
    """
    Get composition
    ---
    tags:
      - Composition
    parameters:
      - name: db
        in: path
        type: string
        required: true
        description: "Nama database (contoh: pure, compo, chelates)"
      - name: name
        in: path
        type: string
        required: true
        description: "Nama komposisi dalam database"
    responses:
      200:
        description: "Detail komposisi"
        schema:
          type: object
      404:
        description: "Database or composition not found"
    """
    module = get_db_module(db)
    if name not in module:
        raise KeyError(f"Composition '{name}' not found in database '{db}'")
    comp = module[name]
    if hasattr(comp, "as_dict"):
        return jsonify(comp.as_dict())
    return jsonify({name: comp})

@app.route("/solution", methods=["POST"])
@limiter.limit("20/minute")
def create_solution():
    """
    Create (dissolve) solution
    ---
    tags:
      - Solution
    consumes:
      - application/json
    parameters:
      - in: body
        name: body
        required: true
        schema:
          $ref: "#/definitions/SolutionCreate"
    responses:
      200:
        description: "Solution object"
        schema:
          $ref: "#/definitions/SolutionResponse"
    """
    payload = request.get_json(force=True)
    validate_schema(payload, schema_solution)

    mass = payload["mass"]
    water = Composition(name=payload.get("water", "RO water"))

    compositions = []
    formulation = []
    for item in payload["components"]:
        db_name = item["db"]
        comp_name = item["name"]
        module = get_db_module(db_name)
        if comp_name not in module:
            raise KeyError(f"Composition '{comp_name}' not found in database '{db_name}'")
        comp = module[comp_name]
        if hasattr(comp, "vector"):
            compositions.append(comp)
        else:
            if isinstance(comp, dict):
                if "macronutrients" in comp or "micronutrients" in comp:
                    merged = {}
                    merged.update(comp.get("macronutrients", {}))
                    merged.update(comp.get("micronutrients", {}))
                    compositions.append(Composition.from_dict({comp_name: merged}))
                else:
                    compositions.append(Composition.from_dict({comp_name: comp}))
            else:
                raise TypeError("Unknown composition type")
        formulation.append(item.get("amount", 0.0))

    solution = Solution.dissolve(mass, water, compositions, formulation)

    return jsonify({
        "mass_total": solution.mass,
        "formulation": solution.formulation.tolist(),
        "compositions": [c.name for c in solution.compositions],
        "resulting_composition": solution.composition.as_dict()
    })

@app.route("/optimize", methods=["POST"])
@limiter.limit("10/minute")
def optimize_solution():
    """
    Optimize solution towards target composition
    ---
    tags:
      - Optimization
    consumes:
      - application/json
    parameters:
      - in: body
        name: body
        required: true
        schema:
          $ref: "#/definitions/OptimizeRequest"
    responses:
      200:
        description: "Optimized solution"
        schema:
          $ref: "#/definitions/SolutionResponse"
    """
    payload = request.get_json(force=True)
    validate_schema(payload, schema_optimize)

    mass = payload["mass"]
    water = Composition(name=payload.get("water", "RO water"))

    compositions = []
    for item in payload["components"]:
        module = get_db_module(item["db"])
        name = item["name"]
        if name not in module:
            raise KeyError(f"Composition '{name}' not found in database '{item['db']}'")
        comp = module[name]
        if hasattr(comp, "vector"):
            compositions.append(comp)
        else:
            if isinstance(comp, dict):
                if "macronutrients" in comp or "micronutrients" in comp:
                    merged = {}
                    merged.update(comp.get("macronutrients", {}))
                    merged.update(comp.get("micronutrients", {}))
                    compositions.append(Composition.from_dict({name: merged}))
                else:
                    compositions.append(Composition.from_dict({name: comp}))
            else:
                raise TypeError("Unknown composition type")

    solution_init = Solution.dissolve(mass, water, compositions)

    target_db = payload["target"]["db"]
    target_name = payload["target"]["name"]
    target_module = get_db_module(target_db)
    if target_name not in target_module:
        raise KeyError(f"Target composition '{target_name}' not found in database '{target_db}'")
    target_comp = target_module[target_name]
    if hasattr(target_comp, "vector"):
        composition_target = target_comp
    else:
        if isinstance(target_comp, dict):
            if "macronutrients" in target_comp or "micronutrients" in target_comp:
                merged = {}
                merged.update(target_comp.get("macronutrients", {}))
                merged.update(target_comp.get("micronutrients", {}))
                composition_target = Composition.from_dict({target_name: merged})
            else:
                composition_target = Composition.from_dict({target_name: target_comp})
        else:
            raise TypeError("Unknown target composition type")

    weights = None
    if "weights" in payload:
        weights = np.array(payload["weights"])

    solution_optimal = optimize(solution_init, composition_target, weights=weights)

    return jsonify({
        "mass_total": solution_optimal.mass,
        "formulation": solution_optimal.formulation.tolist(),
        "compositions": [c.name for c in solution_optimal.compositions],
        "resulting_composition": solution_optimal.composition.as_dict()
    })

@app.route("/optimize-custom", methods=["POST"])
@limiter.limit("10/minute")
def optimize_custom():
    """
    Optimize with custom target vector
    ---
    tags:
      - Optimization
    consumes:
      - application/json
    parameters:
      - in: body
        name: body
        required: true
        schema:
          $ref: "#/definitions/OptimizeCustomRequest"
    responses:
      200:
        description: "Optimized solution"
        schema:
          $ref: "#/definitions/SolutionResponse"
    """
    payload = request.get_json(force=True)
    validate_schema(payload, schema_optimize_custom)

    mass = payload["mass"]
    water = Composition(name="RO water")

    compositions = []
    for item in payload["components"]:
        module = get_db_module(item["db"])
        name = item["name"]
        if name not in module:
            raise KeyError(f"Composition '{name}' not found in database '{item['db']}'")
        comp = module[name]
        if hasattr(comp, "vector"):
            compositions.append(comp)
        else:
            if isinstance(comp, dict):
                if "macronutrients" in comp or "micronutrients" in comp:
                    merged = {}
                    merged.update(comp.get("macronutrients", {}))
                    merged.update(comp.get("micronutrients", {}))
                    compositions.append(Composition.from_dict({name: merged}))
                else:
                    compositions.append(Composition.from_dict({name: comp}))
            else:
                raise TypeError("Unknown composition type")

    solution_init = Solution.dissolve(mass, water, compositions)

    target_vector = np.array(payload["target_vector"])
    composition_target = Composition(name="Custom Target", vector=target_vector)

    solution_optimal = optimize(solution_init, composition_target)

    return jsonify({
        "mass_total": solution_optimal.mass,
        "formulation": solution_optimal.formulation.tolist(),
        "compositions": [c.name for c in solution_optimal.compositions],
        "resulting_composition": solution_optimal.composition.as_dict()
    })

@app.route("/load-yaml", methods=["POST"])
@limiter.limit("6/minute")
def load_yaml():
    """
    Load external YAML file into compositions list (read-only)
    ---
    tags:
      - Database
    consumes:
      - application/json
    parameters:
      - in: body
        name: body
        required: true
        schema:
          $ref: "#/definitions/LoadYamlRequest"
    responses:
      200:
        description: "List of names loaded from YAML"
        schema:
          type: object
          properties:
            loaded:
              type: array
              items:
                type: string
    """
    payload = request.get_json(force=True)
    validate_schema(payload, schema_load_yaml)

    path = payload["path"]
    compositions = load_file(path)

    return jsonify({"loaded": list(compositions.keys())})

# ==========================================================
# Run
# ==========================================================
if __name__ == "__main__":
    app.run(debug=True)
