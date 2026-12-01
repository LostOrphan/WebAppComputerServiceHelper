import django.db.models
import phonenumber_field.modelfields
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('clients', '0002_client_location'),
    ]

    operations = [
        migrations.AlterField(
            model_name='client',
            name='phone_number',
            field=phonenumber_field.modelfields.PhoneNumberField(
                blank=True,
                max_length=128,
                null=True,
                region=None,
            ),
        ),
        migrations.AddConstraint(
            model_name='client',
            constraint=django.db.models.UniqueConstraint(
                fields=('location', 'phone_number'),
                name='unique_client_location_phone',
            ),
        ),
    ]
