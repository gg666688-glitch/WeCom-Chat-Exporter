import unittest
from wecom_bulk.acquire import validate_hover_card, AcquisitionError


def frame(payload):
    return b'22 serialization::archive 18 0 0 1 0 '+str(len(payload)).encode()+b' '+payload


class HoverTypeChecks(unittest.TestCase):
    def test_forward_envelope_can_proceed_to_existing_record_parser(self):
        validate_hover_card(frame(b'\x28\x01\x38\x04'))
    def test_multi_selection_envelope_is_not_a_forwarded_card(self):
        with self.assertRaises(AcquisitionError):validate_hover_card(frame(b'\x28\x00\x38\x04'))
    def test_text_envelope_is_rejected_even_with_an_account(self):
        with self.assertRaises(AcquisitionError):validate_hover_card(frame(b'\x28\x01\x38\x02'))
    def test_ordinary_image_envelope_is_rejected(self):
        with self.assertRaises(AcquisitionError):validate_hover_card(frame(b'\x28\x01\x38\x01'))
    def test_duplicate_account_is_rejected(self):
        with self.assertRaises(ValueError):validate_hover_card(frame(b'\x28\x01\x28\x02\x38\x04'))

    def test_zero_account_native_card_identity(self):
        def varint(v):
            result=bytearray()
            while v>127:result.append((v&127)|128);v>>=7
            result.append(v);return bytes(result)
        payload=b'\x08\x01\x10\x02\x18\x01\x28\x00\x38\x04\x60'+varint(1797257346)
        validate_hover_card(frame(payload))
    def test_zero_account_identity_without_timestamp_rejected(self):
        with self.assertRaises(AcquisitionError):
            validate_hover_card(frame(b'\x08\x01\x10\x02\x18\x01\x28\x00\x38\x04'))
