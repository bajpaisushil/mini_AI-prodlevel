"""Print the API description, from which the web interface generates its types: cd web && npm run api"""

import json

from lab.api.app import create_app

print(json.dumps(create_app().openapi(), indent=1))
