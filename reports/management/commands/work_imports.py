import logging
import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections

from reports.imports import (
    ValidationFailure, claim_job, finish_job, load_contract, source_contents, validate_contents,
)

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Consume durable PostgreSQL import jobs."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Process at most one queued or expired job.")

    def handle(self, *args, once, **options):
        while True:
            if not once:
                close_old_connections()
            job = claim_job()
            if job:
                try:
                    observations, _ = validate_contents(
                        source_contents(job.source), load_contract(job.contract_revision), job.mapping.fields,
                    )
                    finish_job(job, observations)
                except ValidationFailure as exc:
                    finish_job(job, error=str(exc))
                except Exception:
                    logger.exception("Import job %s failed", job.pk)
                    finish_job(job, error="The worker could not process this file. Retry the import.")
            if once:
                return
            if not job:
                time.sleep(2)
