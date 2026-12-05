# academics/migrations/0003_add_ai_models.py
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('academics', '0002_initial'),
        ('enrollment', '0001_initial'),
    ]

    # These models and fields are already created by 0001_initial and 0002_initial (the migrations were regenerated
    # after this one was written), so doing it again broke a fresh "migrate" with "relation already exists".
    # Databases that applied this migration long ago are unaffected: Django never runs an applied migration again.
    operations = []
