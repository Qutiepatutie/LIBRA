import pgvector.django.vector
from django.db import migrations, models


class Migration(migrations.Migration):
    """Note: the generated search_tsv column pins books.title and books.author. Postgres refuses
    ALTER COLUMN ... TYPE on them (e.g. a max_length change) until search_tsv is dropped and re-added."""

    dependencies = [
        ('library', '0018_libby_extensions'),
    ]

    operations = [
        migrations.RunSQL("SET LOCAL lock_timeout = '5s'", migrations.RunSQL.noop),
        migrations.AddField(
            model_name='books',
            name='embedding',
            field=pgvector.django.vector.VectorField(blank=True, dimensions=1536, null=True),
        ),
        migrations.AddField(
            model_name='books',
            name='embedding_hash',
            field=models.CharField(blank=True, max_length=64, null=True),
        ),
        migrations.AddField(
            model_name='books',
            name='embedding_model',
            field=models.CharField(blank=True, max_length=100, null=True),
        ),
        # search_tsv is DB-only (not in model state); all hybrid-search SQL is raw.
        migrations.RunSQL(
            "ALTER TABLE books ADD COLUMN search_tsv tsvector GENERATED ALWAYS AS ("
            "setweight(to_tsvector('simple', coalesce(title, '')), 'A') || "
            "setweight(to_tsvector('simple', coalesce(author, '')), 'B')) STORED",
            reverse_sql="ALTER TABLE books DROP COLUMN IF EXISTS search_tsv",
        ),
        migrations.RunSQL(
            "CREATE INDEX books_search_tsv_gin ON books USING gin (search_tsv)",
            reverse_sql="DROP INDEX IF EXISTS books_search_tsv_gin",
        ),
        migrations.RunSQL(
            "CREATE INDEX books_title_trgm ON books USING gin (title gin_trgm_ops)",
            reverse_sql="DROP INDEX IF EXISTS books_title_trgm",
        ),
        migrations.RunSQL(
            "CREATE INDEX books_author_trgm ON books USING gin (author gin_trgm_ops)",
            reverse_sql="DROP INDEX IF EXISTS books_author_trgm",
        ),
        # Going backwards the operations run in reverse order: this one comes first, so the reverse also
        # fails fast instead of queueing behind another session's lock on the table.
        migrations.RunSQL(migrations.RunSQL.noop, reverse_sql="SET LOCAL lock_timeout = '5s'"),
    ]
