import re
from datetime import timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import check_password, make_password
from django.core.management import call_command
from django.utils import timezone
from rest_framework.test import APITestCase

from accounts.models import City, Location, Voivodeship
from clients.models import Client
from inventory.models import Part, PartCategory, Stock

from .models import (
    LocationServicePrice,
    PublicEmailVerification,
    ServicePricing,
    Ticket,
    TicketAssignmentHistory,
    TicketPart,
    TicketStatusHistory,
)

User = get_user_model()


class ServiceApiTests(APITestCase):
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
        self.owner = User.objects.create_user('owner', password='pass', role=User.Role.OWNER)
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
        self.other_worker = User.objects.create_user(
            'other-worker',
            password='pass',
            role=User.Role.TECHNICIAN,
            location=self.location,
        )
        self.client_record = Client.objects.create(
            first_name='Jan',
            last_name='Kowalski',
            email='jan@example.com',
            phone_number='+48500100100',
            location=self.location,
        )
        self.category = PartCategory.objects.create(name='Dyski')
        self.part = Part.objects.create(
            name='SSD',
            sku='SSD-001',
            category=self.category,
            default_buy_price_net=Decimal('100.00'),
            sell_price_gross=Decimal('150.00'),
        )
        self.stock = Stock.objects.create(
            part=self.part,
            location=self.location,
            quantity=5,
        )

    def create_ticket(
        self,
        status=Ticket.Status.NEW,
        assigned_worker=None,
        client=None,
        location=None,
    ):
        return Ticket.objects.create(
            client=client or self.client_record,
            location=location or self.location,
            assigned_worker=assigned_worker,
            created_by=self.worker,
            device_name='Laptop',
            serial_number='SN-1',
            device_passcode='secret',
            problem_description='Nie uruchamia się',
            status=status,
        )

    def authenticate(self, user=None):
        self.client.force_authenticate(user or self.worker)

    def test_create_ticket_sets_initial_status_code_and_history(self):
        self.authenticate()

        response = self.client.post(
            '/api/service/tickets/',
            {
                'client': self.client_record.id,
                'location': self.location.id,
                'device_name': 'Laptop',
                'device_passcode': 'secret',
                'problem_description': 'Awaria',
            },
            format='json',
        )

        self.assertEqual(response.status_code, 201)
        self.assertRegex(response.data['ticket_code'], re.compile(r'^TCK-[A-F0-9]{6}$'))
        self.assertEqual(response.data['status'], Ticket.Status.NEW)
        self.assertNotIn('device_passcode', response.data)
        self.assertEqual(TicketStatusHistory.objects.count(), 1)

    def test_generated_ticket_codes_are_unique(self):
        first = self.create_ticket()
        second = self.create_ticket()

        self.assertNotEqual(first.ticket_code, second.ticket_code)

    def test_ticket_list_is_scoped_and_paginated(self):
        self.create_ticket()
        self.authenticate()

        response = self.client.get('/api/service/tickets/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 1)

    def test_claim_and_takeover_record_assignment_history(self):
        ticket = self.create_ticket()
        self.authenticate(self.worker)

        claimed = self.client.post(f'/api/service/tickets/{ticket.id}/claim/')
        self.assertEqual(claimed.status_code, 200)
        self.assertEqual(TicketAssignmentHistory.objects.filter(ticket=ticket).count(), 1)
        self.assertEqual(claimed.data['status'], Ticket.Status.DIAGNOSIS)

        self.authenticate(self.other_worker)
        taken_over = self.client.post(
            f'/api/service/tickets/{ticket.id}/take-over/',
        )

        self.assertEqual(taken_over.status_code, 200)
        self.assertEqual(TicketAssignmentHistory.objects.filter(ticket=ticket).count(), 2)
        ticket.refresh_from_db()
        self.assertEqual(ticket.assigned_worker_id, self.other_worker.id)

    def test_allowed_status_transition_records_history_and_invalid_transition_conflicts(self):
        ticket = self.create_ticket(assigned_worker=self.worker)
        self.authenticate(self.worker)

        invalid = self.client.post(
            f'/api/service/tickets/{ticket.id}/change-status/',
            {'status': Ticket.Status.CLOSED},
            format='json',
        )
        self.assertEqual(invalid.status_code, 409)
        self.assertEqual(TicketStatusHistory.objects.filter(ticket=ticket).count(), 1)

        allowed = self.client.post(
            f'/api/service/tickets/{ticket.id}/change-status/',
            {'status': Ticket.Status.DIAGNOSIS, 'comment': 'Rozpoczęto diagnozę'},
            format='json',
        )

        self.assertEqual(allowed.status_code, 200)
        self.assertEqual(allowed.data['status'], Ticket.Status.DIAGNOSIS)
        self.assertEqual(TicketStatusHistory.objects.filter(ticket=ticket).count(), 2)

    def test_assigned_worker_only_can_reveal_device_passcode(self):
        ticket = self.create_ticket(
            status=Ticket.Status.DIAGNOSIS,
            assigned_worker=self.other_worker,
        )
        self.authenticate(self.worker)
        denied = self.client.get(
            f'/api/service/tickets/{ticket.id}/device-passcode/',
        )
        self.authenticate(self.other_worker)
        allowed = self.client.get(
            f'/api/service/tickets/{ticket.id}/device-passcode/',
        )

        self.assertEqual(denied.status_code, 403)
        self.assertEqual(allowed.data['device_passcode'], 'secret')

    def test_waiting_for_parts_can_return_to_diagnosis(self):
        ticket = self.create_ticket(
            status=Ticket.Status.DIAGNOSIS,
            assigned_worker=self.worker,
        )
        self.authenticate(self.worker)

        waiting = self.client.post(
            f'/api/service/tickets/{ticket.id}/wait-for-parts/',
        )
        returned = self.client.post(
            f'/api/service/tickets/{ticket.id}/return-to-diagnosis/',
        )

        self.assertEqual(waiting.status_code, 200)
        self.assertEqual(waiting.data['status'], Ticket.Status.WAITING_FOR_PARTS)
        self.assertEqual(returned.status_code, 200)
        self.assertEqual(returned.data['status'], Ticket.Status.DIAGNOSIS)

    def test_start_repair_reserves_stock(self):
        ticket = self.create_ticket(
            status=Ticket.Status.DIAGNOSIS,
            assigned_worker=self.worker,
        )
        ticket_part = TicketPart.objects.create(
            ticket=ticket,
            part=self.part,
            quantity=2,
            price_at_use=Decimal('150.00'),
        )
        self.authenticate(self.worker)

        response = self.client.post(
            f'/api/service/tickets/{ticket.id}/change-status/',
            {'status': Ticket.Status.IN_PROGRESS},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        self.stock.refresh_from_db()
        ticket_part.refresh_from_db()
        self.assertEqual(self.stock.quantity, 3)
        self.assertTrue(ticket_part.stock_reserved)

    def test_insufficient_stock_blocks_starting_repair_without_changing_stock(self):
        ticket = self.create_ticket(
            status=Ticket.Status.DIAGNOSIS,
            assigned_worker=self.worker,
        )
        ticket_part = TicketPart.objects.create(
            ticket=ticket,
            part=self.part,
            quantity=10,
            price_at_use=Decimal('150.00'),
        )
        self.authenticate(self.worker)

        response = self.client.post(
            f'/api/service/tickets/{ticket.id}/change-status/',
            {'status': Ticket.Status.IN_PROGRESS},
            format='json',
        )

        self.assertEqual(response.status_code, 409)
        self.stock.refresh_from_db()
        ticket.refresh_from_db()
        ticket_part.refresh_from_db()
        self.assertEqual(self.stock.quantity, 5)
        self.assertEqual(ticket.status, Ticket.Status.DIAGNOSIS)
        self.assertFalse(ticket_part.stock_reserved)

    def test_adding_part_reserves_stock_and_keeps_price_snapshot(self):
        ticket = self.create_ticket(
            status=Ticket.Status.DIAGNOSIS,
            assigned_worker=self.worker,
        )
        self.authenticate(self.worker)

        response = self.client.post(
            '/api/service/ticket-parts/',
            {
                'ticket': ticket.id,
                'part': self.part.id,
                'quantity': 2,
            },
            format='json',
        )

        self.assertEqual(response.status_code, 201)
        ticket_part = TicketPart.objects.get(ticket=ticket)
        self.stock.refresh_from_db()
        self.assertEqual(self.stock.quantity, 3)
        self.assertTrue(ticket_part.stock_reserved)
        self.assertEqual(ticket_part.price_at_use, Decimal('150.00'))

        self.part.sell_price_gross = Decimal('200.00')
        self.part.save(update_fields=['sell_price_gross'])
        ticket_part.refresh_from_db()
        self.assertEqual(ticket_part.price_at_use, Decimal('150.00'))

    def test_adding_unavailable_part_during_repair_returns_400_without_mutation(self):
        ticket = self.create_ticket(
            status=Ticket.Status.IN_PROGRESS,
            assigned_worker=self.worker,
        )
        self.authenticate(self.worker)

        response = self.client.post(
            '/api/service/ticket-parts/',
            {
                'ticket': ticket.id,
                'part': self.part.id,
                'quantity': 10,
            },
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.stock.refresh_from_db()
        self.assertEqual(self.stock.quantity, 5)
        self.assertFalse(TicketPart.objects.filter(ticket=ticket).exists())

    def test_ticket_part_quantity_must_be_positive(self):
        ticket = self.create_ticket(
            status=Ticket.Status.DIAGNOSIS,
            assigned_worker=self.worker,
        )
        self.authenticate(self.worker)

        response = self.client.post(
            '/api/service/ticket-parts/',
            {'ticket': ticket.id, 'part': self.part.id, 'quantity': 0},
            format='json',
        )

        self.assertEqual(response.status_code, 400)

    @patch('service.views.send_mail')
    def test_ready_status_sends_notification(self, send_mail):
        ticket = self.create_ticket(
            status=Ticket.Status.IN_PROGRESS,
            assigned_worker=self.worker,
        )
        self.authenticate(self.worker)

        response = self.client.post(
            f'/api/service/tickets/{ticket.id}/change-status/',
            {'status': Ticket.Status.READY},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        send_mail.assert_called_once()
        self.assertIn(self.location.name, send_mail.call_args.kwargs['message'])

    @patch('service.views.send_mail', side_effect=ConnectionError('mail down'))
    def test_email_failure_does_not_block_ready_status(self, send_mail):
        ticket = self.create_ticket(
            status=Ticket.Status.IN_PROGRESS,
            assigned_worker=self.worker,
        )
        self.authenticate(self.worker)

        response = self.client.post(
            f'/api/service/tickets/{ticket.id}/change-status/',
            {'status': Ticket.Status.READY},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        ticket.refresh_from_db()
        self.assertEqual(ticket.status, Ticket.Status.READY)

    @patch('service.views.send_mail')
    def test_public_email_tracking_hashes_code_and_returns_only_matching_tickets(self, send_mail):
        ticket = self.create_ticket()
        other_client = Client.objects.create(
            first_name='Anna',
            last_name='Nowak',
            email='anna@example.com',
            location=self.other_location,
        )
        other_ticket = self.create_ticket(
            client=other_client,
            location=self.other_location,
        )

        requested = self.client.post(
            '/api/service/public-track/request-code/',
            {'email': self.client_record.email},
            format='json',
        )
        self.assertEqual(requested.status_code, 202)
        message = send_mail.call_args.kwargs['message']
        code = re.search(r'\b\d{6}\b', message).group(0)
        verification = PublicEmailVerification.objects.get(email=self.client_record.email)
        self.assertNotEqual(verification.code_hash, code)
        self.assertTrue(check_password(code, verification.code_hash))
        self.assertGreater(verification.expires_at, timezone.now())

        wrong_code = '000000' if code != '000000' else '000001'
        invalid = self.client.post(
            '/api/service/public-track/verify-code/',
            {'email': self.client_record.email, 'code': wrong_code},
            format='json',
        )
        self.assertEqual(invalid.status_code, 400)
        verified = self.client.post(
            '/api/service/public-track/verify-code/',
            {'email': self.client_record.email, 'code': code},
            format='json',
        )
        self.assertEqual(verified.status_code, 200)

        tickets = self.client.post(
            '/api/service/public-track/tickets/',
            {'tracking_token': verified.data['tracking_token']},
            format='json',
        )

        self.assertEqual(tickets.status_code, 200)
        returned_codes = {item['ticket_code'] for item in tickets.data['results']}
        self.assertEqual(returned_codes, {ticket.ticket_code})
        self.assertNotIn(other_ticket.ticket_code, returned_codes)

    def test_expired_public_email_code_is_rejected(self):
        verification = PublicEmailVerification.objects.create(
            email=self.client_record.email,
            code_hash=make_password('123456'),
            expires_at=timezone.now() - timedelta(seconds=1),
        )

        response = self.client.post(
            '/api/service/public-track/verify-code/',
            {'email': verification.email, 'code': '123456'},
            format='json',
        )

        self.assertEqual(response.status_code, 400)

    def test_manager_can_change_service_price_only_for_own_location(self):
        self.client.force_authenticate(self.owner)
        service_response = self.client.post(
            '/api/service/services/',
            {'name': 'Diagnoza', 'default_price': '100.00'},
            format='json',
        )
        service = ServicePricing.objects.get(pk=service_response.data['id'])

        self.client.force_authenticate(self.manager)
        own_override = self.client.post(
            '/api/service/location-service-prices/',
            {
                'location': self.location.id,
                'service': service.id,
                'custom_price': '75.00',
            },
            format='json',
        )
        other_override = self.client.post(
            '/api/service/location-service-prices/',
            {
                'location': self.other_location.id,
                'service': service.id,
                'custom_price': '50.00',
            },
            format='json',
        )

        self.assertEqual(service_response.status_code, 201)
        self.assertEqual(own_override.status_code, 201)
        self.assertEqual(other_override.status_code, 400)
        service.refresh_from_db()
        self.assertEqual(service.default_price, Decimal('100.00'))
        self.assertEqual(
            LocationServicePrice.objects.get(location=self.location, service=service).custom_price,
            Decimal('75.00'),
        )
        self.assertFalse(
            LocationServicePrice.objects.filter(
                location=self.other_location,
                service=service,
            ).exists(),
        )

    def test_negative_global_service_price_is_rejected(self):
        self.client.force_authenticate(self.owner)

        response = self.client.post(
            '/api/service/services/',
            {'name': 'Diagnoza', 'default_price': '-1'},
            format='json',
        )

        self.assertEqual(response.status_code, 400)

    def test_cleanup_public_email_verifications_preserves_rate_limit_window(self):
        now = timezone.now()
        old_verification = PublicEmailVerification.objects.create(
            email='old@example.com',
            code_hash='unused',
            expires_at=now - timedelta(hours=2),
        )
        recent_expired_verification = PublicEmailVerification.objects.create(
            email='recent@example.com',
            code_hash='unused',
            expires_at=now - timedelta(minutes=1),
        )
        PublicEmailVerification.objects.filter(pk=old_verification.pk).update(
            created_at=now - timedelta(hours=2),
        )
        PublicEmailVerification.objects.filter(pk=recent_expired_verification.pk).update(
            created_at=now - timedelta(minutes=30),
        )

        output = StringIO()
        call_command('cleanup_public_email_verifications', stdout=output)

        self.assertFalse(
            PublicEmailVerification.objects.filter(pk=old_verification.pk).exists(),
        )
        self.assertTrue(
            PublicEmailVerification.objects.filter(pk=recent_expired_verification.pk).exists(),
        )
        self.assertIn('Usunięto rekordów: 1', output.getvalue())
