import unittest
import sqlite3
from orders import process, quote


class TestOrders(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.sent = []
        self.rows = {'a':dict(name='Sugar',name_marathi='साखर',unit='kg',price=44)}
        self.items = [dict(name='साखर',qty='500',unit='g')]

    def message(self, mid, text='', sender='1', intent='order', fail=False):
        def notify(phone,body):
            if fail:
                raise RuntimeError()
            self.sent.append((phone,body))
            return 'wamid'
        return process(self.db,sender,mid,text,lambda:dict(items=self.items,intent=intent),
                       lambda items,q:quote(items,self.rows,q),notify,lambda:'hello')

    def test_photo(self):
        self.assertIn('₹22.00', self.message('a'))
        self.assertIn('No pending', self.message('b','yes','2'))
        self.rows['a']['price']=50
        self.assertIn('₹25.00',self.message('c','yes'))
        self.assertFalse(self.sent)
        self.assertIn('confirmed',self.message('d','yes'))
        self.assertIsNone(self.message('d','yes'))
        self.message('e','yes')
        self.assertEqual(len(self.sent),1)

    def test_cancel(self):
        self.message('a')
        self.message('b','NO')
        self.message('c','YES')
        self.assertFalse(self.sent)

    def test_ambiguity(self):
        self.rows['b']=self.rows['a']
        self.assertNotIn('YES',self.message('a'))

    def test_price(self):
        self.rows['a']['unit_rates']={'g':0.06}
        self.assertIn('₹30.00',self.message('a','rate?',intent='price'))
        self.assertIn('No pending',self.message('b','YES'))

    def test_failure(self):
        self.message('a')
        self.assertIn('unverified',self.message('b','yes',fail=True))
        self.assertEqual(self.db.execute('SELECT status FROM orders').fetchone()[0],'pending')

    def test_missing(self):
        self.items[0]['qty']=''
        self.assertNotIn('YES',self.message('a'))
