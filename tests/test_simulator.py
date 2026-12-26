import unittest

from juicenetcli.errors import Error
from juicenetcli.simulator import Simulator


class SimulatorTests(unittest.TestCase):
    def test_native_examples(self):
        for vendor, command in [("huawei", "port default vlan 17"), ("cisco", "switchport access vlan 17")]:
            device = Simulator(vendor)
            base = device.snapshot()
            device.start("")
            device.execute("vlan 17")
            port = next(iter(base.ports))
            device.start("interface " + port)
            device.execute(command)
            self.assertEqual(device.snapshot().ports[port].access_vlan, 17)
            self.assertNotIn(17, base.vlans)

    def test_reject_wrong_vendor(self):
        d = Simulator("huawei")
        d.start("interface GigabitEthernet0/0/1")
        with self.assertRaisesRegex(Error, "E5002"):
            d.execute("switchport mode trunk")

    def test_ack_loss(self):
        d = Simulator("cisco", "disconnect")
        d.start("")
        with self.assertRaisesRegex(Error, "E2003"):
            d.execute("vlan 5")
        self.assertIn(5, d.state.vlans)
        with self.assertRaisesRegex(Error, "E2003"):
            d.snapshot()
