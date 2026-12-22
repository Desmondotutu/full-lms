"""Export published grades in the SIS push flat-file format (H13).

    python manage.py export_sis_grades --output /srv/sis/out/grades.csv
    python manage.py export_sis_grades --course-code AV101   # to stdout
"""

from django.core.management.base import BaseCommand

from connectors.sis_flatfile import export_grades_csv


class Command(BaseCommand):
    help = "Export published grades as SIS flat-file CSV."

    def add_arguments(self, parser):
        parser.add_argument("--output", default="",
                            help="File to write (default: stdout).")
        parser.add_argument("--course-code", default="")
        parser.add_argument("--term-code", default="")

    def handle(self, *args, **options):
        text = export_grades_csv(course_code=options["course_code"],
                                 term_code=options["term_code"])
        if options["output"]:
            with open(options["output"], "w", encoding="utf-8",
                      newline="") as fh:
                fh.write(text)
            rows = max(text.count("\n") - 1, 0)
            self.stdout.write(f"Wrote {rows} grade row(s) to {options['output']}")
        else:
            self.stdout.write(text, ending="")
