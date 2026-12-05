from django.db import migrations, models


class Migration(migrations.Migration):
    """Some thesis titles in the library's records run past 200 characters."""

    dependencies = [
        ('library', '0017_bookrecommendation'),
    ]

    operations = [
        migrations.AlterField(
            model_name='books',
            name='title',
            field=models.CharField(max_length=300),
        ),
    ]
