from django.contrib.auth import get_user_model
from django.db.models.deletion import ProtectedError
from rest_framework.test import APITestCase

from accounts.models import City, Location, Voivodeship
from service.models import Ticket

from .models import Client

User = get_user_model()


class ClientApiTests(APITestCase):
    def setUp(self):
        voivodeship = Voivodeship.objects.create(code='PM', name='Pomorskie')
        city = City.objects.create(
            name='Gdansk',
            simc_code='2261011',
            locality_type='96',
            voivodeship=voivodeship,
            county_code='101',
            municipality_code='01',
            municipality_type='1',
        )
        self.location = Location.objects.create(
            name='Centrum',
            address='Dluga 1',
            postal_code='80-001',
            city=city,
        )
        self.other_location = Location.objects.create(
            name='Wrzeszcz',
            address='Grunwaldzka 2',
            postal_code='80-002',
            city=city,
        )
        self.manager = User.objects.create_user(
            'manager',
            password='pass',
            role=User.Role.MANAGER,
            location=self.location,
        )
        self.worker = User.objects.create_user(
            'worker',
            password='pass',
            role=User.Role.TECHNICIAN,
            location=self.location,
        )
        self.owner = User.objects.create_user('owner', password='pass', role=User.Role.OWNER)
        self.client_record = Client.objects.create(
            first_name='Jan',
            last_name='Kowalski',
            email='jan@example.com',
            phone_number='+48500100100',
            location=self.location,
        )
        self.other_client = Client.objects.create(
            first_name='Anna',
            last_name='Nowak',
            email='anna@example.com',
            phone_number='+48500100101',
            location=self.other_location,
        )

    def create_ticket(self, client, location=None):
        return Ticket.objects.create(
            client=client,
            location=location or self.location,
            created_by=self.worker,
            device_name='Laptop',
            problem_description='Nie uruchamia się',
        )

    def test_worker_can_list_and_create_client_in_own_location(self):
        self.client.force_authenticate(self.worker)
        created = self.client.post(
            '/api/clients/clients/',
            {
                'first_name': 'Piotr',
                'last_name': 'Lis',
                'phone_number': '+48500100102',
                'email': 'piotr@example.com',
            },
            format='json',
        )
        listed = self.client.get('/api/clients/clients/')

        self.assertEqual(created.status_code, 201)
        self.assertEqual(Client.objects.get(first_name='Piotr').location_id, self.location.id)
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(listed.data['count'], 2)

    def test_staff_see_directly_assigned_and_ticket_linked_clients_only(self):
        ticket_linked_client = Client.objects.create(
            first_name='Ewa',
            last_name='Lis',
            email='ewa@example.com',
            location=self.other_location,
        )
        self.create_ticket(ticket_linked_client)

        for user in [self.manager, self.worker]:
            self.client.force_authenticate(user)
            response = self.client.get('/api/clients/clients/')
            returned_ids = {item['id'] for item in response.data['results']}

            self.assertEqual(response.status_code, 200)
            self.assertEqual(returned_ids, {self.client_record.id, ticket_linked_client.id})

    def test_owner_sees_clients_from_all_locations(self):
        self.client.force_authenticate(self.owner)

        response = self.client.get('/api/clients/clients/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 2)

    def test_staff_cannot_retrieve_client_outside_their_location_scope(self):
        self.client.force_authenticate(self.manager)

        response = self.client.get(f'/api/clients/clients/{self.other_client.id}/')

        self.assertEqual(response.status_code, 404)

    def test_worker_and_manager_can_update_client(self):
        self.client.force_authenticate(self.worker)
        worker_response = self.client.patch(
            f'/api/clients/clients/{self.client_record.id}/',
            {'first_name': 'Changed'},
            format='json',
        )
        self.client.force_authenticate(self.manager)
        manager_response = self.client.patch(
            f'/api/clients/clients/{self.client_record.id}/',
            {'first_name': 'Changed'},
            format='json',
        )

        self.assertEqual(worker_response.status_code, 200)
        self.assertEqual(manager_response.status_code, 200)

    def test_delete_anonymizes_and_preserves_ticket_history(self):
        ticket = self.create_ticket(self.client_record)
        self.client.force_authenticate(self.manager)

        response = self.client.delete(f'/api/clients/clients/{self.client_record.id}/')

        self.assertEqual(response.status_code, 204)
        self.client_record.refresh_from_db()
        ticket.refresh_from_db()
        self.assertEqual(self.client_record.first_name, 'Klient')
        self.assertEqual(self.client_record.last_name, f'#{self.client_record.id}')
        self.assertIsNone(self.client_record.phone_number)
        self.assertIsNone(self.client_record.email)
        self.assertTrue(self.client_record.is_anonymized)
        self.assertEqual(ticket.client_id, self.client_record.id)

    def test_physical_delete_is_protected_when_client_has_ticket(self):
        self.create_ticket(self.client_record)

        with self.assertRaises(ProtectedError):
            self.client_record.delete()

    def test_anonymize_action_rejects_repeated_anonymization(self):
        self.client.force_authenticate(self.manager)
        first = self.client.post(
            f'/api/clients/clients/{self.client_record.id}/anonymize/',
        )
        second = self.client.post(
            f'/api/clients/clients/{self.client_record.id}/anonymize/',
        )

        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 400)

    def test_search_supports_email_and_phone_number(self):
        self.client.force_authenticate(self.manager)
        email_response = self.client.get(
            '/api/clients/clients/?search=jan@example.com',
        )
        phone_response = self.client.get(
            '/api/clients/clients/?search=%2B48500100100',
        )

        self.assertEqual(email_response.status_code, 200)
        self.assertEqual(email_response.data['results'][0]['id'], self.client_record.id)
        self.assertEqual(phone_response.status_code, 200)
        self.assertEqual(phone_response.data['results'][0]['id'], self.client_record.id)
