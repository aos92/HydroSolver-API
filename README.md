# HydroSolver API

HydroSolver API is a RESTful service built with Flask for calculating and optimizing hydroponic nutrient solutions.
It provides endpoints to create nutrient solutions, retrieve compositions from built-in databases, and perform optimization toward target nutrient profiles.

The API includes:

* Swagger (OpenAPI 2.0) documentation via Flasgger
* JSON Schema validation
* Rate limiting via Flask-Limiter
* Structured error handling
* Modular hydroponic composition database support


## Features

* Create nutrient solutions from database compositions
* Optimize solution formulation toward a target nutrient composition
* Optimize using a custom nutrient vector
* Load external YAML composition files (read-only)
* Automatic API documentation at `/docs/`
* Built-in rate limiting protection
* Structured validation and error responses

