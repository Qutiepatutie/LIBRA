from django.db import migrations


class Migration(migrations.Migration):
    """Alone on purpose: on production this must run with the project owner present.

    Reverse is a no-op; other objects may depend on the extensions, so they are never dropped.
    """

    dependencies = [
        ('library', '0017_bookrecommendation'),
    ]

    operations = [
        migrations.RunSQL(
            "CREATE EXTENSION IF NOT EXISTS vector; CREATE EXTENSION IF NOT EXISTS pg_trgm;",
            reverse_sql=migrations.RunSQL.noop,
        ),
    ]
