import re
from decimal import Decimal

from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase

from accounts.models import City, Location, Voivodeship

from .models import Part, PartCategory, Stock

User = get_user_model()


class InventoryApiTests(APITestCase):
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
            quantity=2,
            min_quantity=2,
        )
        self.other_stock = Stock.objects.create(
            part=self.part,
            location=self.other_location,
            quantity=10,
        )

    def test_worker_sees_only_own_stock_even_when_querying_other_location(self):
        self.client.force_authenticate(self.worker)

        response = self.client.get(
            f'/api/inventory/stock/?location={self.other_location.id}',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(response.data['results'][0]['location']['id'], self.location.id)

    def test_owner_can_filter_stock_by_location_and_category(self):
        self.client.force_authenticate(self.owner)

        response = self.client.get(
            f'/api/inventory/stock/?location={self.other_location.id}'
            f'&category={self.category.id}',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(
            response.data['results'][0]['location']['id'],
            self.other_location.id,
        )

    def test_worker_can_read_categories_but_only_owner_can_manage_them(self):
        self.client.force_authenticate(self.worker)
        listed = self.client.get('/api/inventory/categories/')
        denied_create = self.client.post(
            '/api/inventory/categories/',
            {'name': 'Nowa kategoria'},
            format='json',
        )
        denied_delete = self.client.delete(
            f'/api/inventory/categories/{self.category.id}/',
        )

        self.assertEqual(listed.status_code, 200)
        self.assertEqual(denied_create.status_code, 403)
        self.assertEqual(denied_delete.status_code, 403)

        self.client.force_authenticate(self.owner)
        created = self.client.post(
            '/api/inventory/categories/',
            {'name': 'Nowa kategoria'},
            format='json',
        )
        deleted = self.client.delete(f'/api/inventory/categories/{created.data["id"]}/')
        self.assertEqual(created.status_code, 201)
        self.assertEqual(deleted.status_code, 204)

    def test_worker_can_create_part_and_get_initial_stock_row(self):
        self.client.force_authenticate(self.worker)

        response = self.client.post(
            '/api/inventory/parts/',
            {
                'name': 'RAM',
                'category': self.category.id,
                'default_buy_price_net': '50.00',
                'sell_price_gross': '80.00',
                'unit': 'PCS',
            },
            format='json',
        )

        self.assertEqual(response.status_code, 201)
        self.assertTrue(
            Stock.objects.filter(
                part_id=response.data['id'],
                location=self.location,
            ).exists(),
        )

    def test_generated_skus_are_formatted_unique_and_increase_sequentially(self):
        first = Part.objects.create(
            name='RAM',
            category=self.category,
            default_buy_price_net=Decimal('50.00'),
            sell_price_gross=Decimal('80.00'),
        )
        second = Part.objects.create(
            name='GPU',
            category=self.category,
            default_buy_price_net=Decimal('200.00'),
            sell_price_gross=Decimal('300.00'),
        )

        self.assertRegex(first.sku, re.compile(r'^PRT-\d{6}$'))
        self.assertRegex(second.sku, re.compile(r'^PRT-\d{6}$'))
        self.assertNotEqual(first.sku, second.sku)
        self.assertGreater(int(second.sku[4:]), int(first.sku[4:]))

    def test_worker_cannot_delete_part_but_owner_can(self):
        self.client.force_authenticate(self.worker)
        denied = self.client.delete(f'/api/inventory/parts/{self.part.id}/')
        self.client.force_authenticate(self.owner)
        allowed = self.client.delete(f'/api/inventory/parts/{self.part.id}/')

        self.assertEqual(denied.status_code, 403)
        self.assertEqual(allowed.status_code, 204)

    def test_duplicate_stock_pair_is_rejected_by_api(self):
        self.client.force_authenticate(self.owner)

        response = self.client.post(
            '/api/inventory/stock/',
            {
                'part': self.part.id,
                'location': self.location.id,
                'quantity': 1,
                'min_quantity': 0,
            },
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            Stock.objects.filter(part=self.part, location=self.location).count(),
            1,
        )

    def test_negative_prices_and_invalid_receive_quantity_are_rejected(self):
        self.client.force_authenticate(self.manager)
        invalid_part = self.client.post(
            '/api/inventory/parts/',
            {
                'name': 'Invalid',
                'category': self.category.id,
                'default_buy_price_net': '-1',
                'sell_price_gross': '2',
                'unit': 'PCS',
            },
            format='json',
        )
        invalid_quantity = self.client.post(
            '/api/inventory/stock/receive-goods/',
            {'identifier': self.part.sku, 'quantity': 'invalid'},
            format='json',
        )

        self.assertEqual(invalid_part.status_code, 400)
        self.assertEqual(invalid_quantity.status_code, 400)

    def test_receive_goods_increases_stock(self):
        self.client.force_authenticate(self.worker)

        response = self.client.post(
            '/api/inventory/stock/receive-goods/',
            {'identifier': self.part.sku, 'quantity': 3},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        self.stock.refresh_from_db()
        self.assertEqual(self.stock.quantity, 5)

    def test_low_stock_endpoint_returns_threshold_matches(self):
        self.client.force_authenticate(self.owner)

        response = self.client.get('/api/inventory/stock/low-stock/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 1)
        self.assertTrue(response.data['results'][0]['is_low_stock'])
