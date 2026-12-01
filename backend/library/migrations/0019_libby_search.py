import pgvector.django.vector
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('library', '0018_libby_extensions'),
    ]

    operations = [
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
    ]
