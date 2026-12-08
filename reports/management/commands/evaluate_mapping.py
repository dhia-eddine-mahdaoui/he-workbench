import json

from django.core.management.base import BaseCommand, CommandError

from reports.imports import load_contract
from reports.mapping_suggestions import ai_enabled, benchmark


class Command(BaseCommand):
    help = "Compare the alias dictionary with optional live AI on a fixed renamed and ambiguous header fixture."

    def add_arguments(self, parser):
        parser.add_argument("--live", action="store_true", help="Send the fixed synthetic benchmark headers to OpenAI.")

    def handle(self, *args, live=False, **options):
        contract = load_contract()
        result = {"alias_dictionary": benchmark(contract, False)}
        if live:
            if not ai_enabled():
                raise CommandError("Set WORKBENCH_MAPPING_AI_MODEL and WORKBENCH_MAPPING_AI_API_KEY first.")
            result["model"] = benchmark(contract, True)
        self.stdout.write(json.dumps(result, indent=2))
