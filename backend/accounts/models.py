from django.db import models
from django.contrib.auth.models import AbstractUser, UserManager
from phonenumber_field.modelfields import PhoneNumberField
from django.core.exceptions import ValidationError

class Voivodeship(models.Model):
    code = models.CharField(max_length=2, unique=True)
    name = models.CharField(max_length=100)
    class Meta:
        verbose_name_plural = "Voivodeships"
        ordering = ['name']
    def __str__(self):
        return self.name
#import z SIMC
class City(models.Model):
    name = models.CharField(max_length=150)
    simc_code = models.CharField(max_length=7, unique=True)
    simc_parent_code = models.CharField(max_length=7, blank=True)
    locality_type = models.CharField(max_length=3)
    voivodeship = models.ForeignKey(Voivodeship, on_delete=models.PROTECT)
    county_code = models.CharField(max_length=3)
    municipality_code = models.CharField(max_length=3)
    municipality_type = models.CharField(max_length=1)
    class Meta:
        verbose_name_plural = "Cities"
        ordering = ['name', 'voivodeship__name']
    def __str__(self):
        return self.name
    
class Location(models.Model):
    name = models.CharField(max_length=100)
    address = models.CharField(max_length=255)
    postal_code = models.CharField(max_length=10)
    city = models.ForeignKey(City, on_delete=models.PROTECT, related_name='locations')
    phone_number = PhoneNumberField(blank=True)
    email = models.EmailField(blank=True)
    is_active = models.BooleanField(default=True)

    def save(self, *args, **kwargs):
        is_new = self.pk is None
        super().save(*args, **kwargs)
        if is_new:
            LocationOpeningHours.objects.bulk_create([
                LocationOpeningHours(location=self, weekday=weekday, is_closed=True)
                for weekday, _ in LocationOpeningHours.Weekday.choices
            ])

    def __str__(self):
        return f"{self.name} - {self.city.name}"


class LocationOpeningHours(models.Model):
    class Weekday(models.IntegerChoices):
        MONDAY = 0, 'Poniedziałek'
        TUESDAY = 1, 'Wtorek'
        WEDNESDAY = 2, 'Środa'
        THURSDAY = 3, 'Czwartek'
        FRIDAY = 4, 'Piątek'

    location = models.ForeignKey(Location, on_delete=models.CASCADE, related_name='opening_hours')
    weekday = models.PositiveSmallIntegerField(choices=Weekday.choices)
    opens_at = models.TimeField(null=True, blank=True)
    closes_at = models.TimeField(null=True, blank=True)
    is_closed = models.BooleanField(default=False)

    class Meta:
        ordering = ['weekday']
        constraints = [
            models.UniqueConstraint(
                fields=['location', 'weekday'],
                name='unique_location_opening_hours_day',
            ),
        ]

    def clean(self):
        if self.is_closed:
            return
        if not self.opens_at or not self.closes_at:
            raise ValidationError('Godziny otwarcia muszą zawierać początek i koniec.')
        if self.closes_at <= self.opens_at:
            raise ValidationError('Godzina zamknięcia musi być późniejsza niż godzina otwarcia.')

class CustomUserManager(UserManager):
    def create_superuser(self, username, email=None, password=None, **extra_fields):
        extra_fields['role'] = 'OWNER'
        extra_fields['location'] = None
        extra_fields['is_staff'] = True
        extra_fields['is_superuser'] = True
        extra_fields['is_active'] = True

        return self.create_user(
            username=username,
            email=email,
            password=password,
            **extra_fields,
        )


class CustomUser(AbstractUser):
    class Role(models.TextChoices):
        OWNER = 'OWNER', 'Administrator'
        MANAGER = 'MANAGER', 'Kierownik oddzialu'
        TECHNICIAN = 'TECHNICIAN', 'Serwisant'
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.TECHNICIAN)
    location = models.ForeignKey(Location,on_delete=models.SET_NULL,null=True,blank=True,related_name='employees')
    objects = CustomUserManager()

    def __str__(self):
        return f"{self.username} ({self.get_role_display()})"
    #Dane dziedziczone z AbstractUser:
    #username (taktowane rowniez login)
    #password
    #first_name
    #last_name
    #email [bedzie pomijane]
    #is_staff
    #is_active
    #date_joined
    #last_login