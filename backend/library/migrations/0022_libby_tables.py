import django.db.models.deletion
import pgvector.django.vector
from django.db import migrations, models

RLS_TABLES = ("policy_chunks", "libby_message_log", "libby_daily_usage")

ENABLE_RLS = "".join(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY; " for t in RLS_TABLES)
DISABLE_RLS = "".join(f"ALTER TABLE {t} DISABLE ROW LEVEL SECURITY; " for t in RLS_TABLES)

# Defense in depth for the Supabase Data API; a no-op where the roles do not exist (local Postgres).
# RLS is not FORCEd, so the owner role Django connects as is unaffected.
REVOKE_API_ROLES = """
DO $$
DECLARE r text;
BEGIN
    FOREACH r IN ARRAY ARRAY['anon', 'authenticated'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
            EXECUTE format('REVOKE ALL ON policy_chunks, libby_message_log, libby_daily_usage FROM %I', r);
            EXECUTE format(
                'REVOKE ALL ON SEQUENCE policy_chunks_id_seq, libby_message_log_id_seq, libby_daily_usage_id_seq FROM %I',
                r
            );
        END IF;
    END LOOP;
END $$;
"""


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0002_userprofile_education_level_userprofile_year_level'),
        ('library', '0021_libby_search'),
    ]

    operations = [
        migrations.RunSQL("SET LOCAL lock_timeout = '5s'", migrations.RunSQL.noop),
        migrations.CreateModel(
            name='LibbyMessageLog',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True, db_index=True)),
                ('question', models.TextField()),
                ('answer', models.TextField(blank=True)),
                ('tools', models.JSONField(default=list)),
                ('input_tokens', models.PositiveIntegerField(default=0)),
                ('cached_tokens', models.PositiveIntegerField(default=0)),
                ('output_tokens', models.PositiveIntegerField(default=0)),
                ('reasoning_tokens', models.PositiveIntegerField(default=0)),
                ('embed_tokens', models.PositiveIntegerField(default=0)),
                ('latency_ms', models.PositiveIntegerField(default=0)),
                ('status', models.CharField(choices=[('ok', 'Ok'), ('fallback', 'Fallback'), ('refused', 'Refused'), ('error', 'Error'), ('rate_limited', 'Rate Limited')], max_length=20)),
                ('model', models.CharField(blank=True, max_length=100)),
                ('reasoning_effort', models.CharField(blank=True, max_length=20)),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='accounts.userprofile')),
            ],
            options={
                'db_table': 'libby_message_log',
            },
        ),
        migrations.CreateModel(
            name='PolicyChunk',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('source_doc', models.CharField(max_length=100)),
                ('section', models.CharField(max_length=100)),
                ('title', models.CharField(max_length=255)),
                ('text', models.TextField()),
                ('text_hash', models.CharField(max_length=64)),
                ('embedding', pgvector.django.vector.VectorField(blank=True, dimensions=1536, null=True)),
                ('embedding_model', models.CharField(blank=True, max_length=100, null=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
            ],
            options={
                'db_table': 'policy_chunks',
                'constraints': [models.UniqueConstraint(fields=('source_doc', 'section'), name='policy_chunk_doc_section_unique')],
            },
        ),
        migrations.CreateModel(
            name='LibbyDailyUsage',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('day', models.DateField()),
                ('count', models.PositiveIntegerField(default=0)),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='accounts.userprofile')),
            ],
            options={
                'db_table': 'libby_daily_usage',
                'constraints': [models.UniqueConstraint(fields=('user', 'day'), name='libby_usage_user_day_unique')],
            },
        ),
        migrations.RunSQL(ENABLE_RLS, reverse_sql=DISABLE_RLS),
        migrations.RunSQL(REVOKE_API_ROLES, reverse_sql=migrations.RunSQL.noop),
        # Going backwards the operations run in reverse order: this one comes first, so the reverse also
        # fails fast instead of queueing behind another session's lock on the table.
        migrations.RunSQL(migrations.RunSQL.noop, reverse_sql="SET LOCAL lock_timeout = '5s'"),
    ]
