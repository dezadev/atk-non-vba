from unittest import TestCase
from unittest.mock import patch

from atk import credentials


class FakeKeyring:
    def __init__(self):
        self.values = {}

    def get_password(self, service, username):
        return self.values.get((service, username))

    def set_password(self, service, username, password):
        self.values[(service, username)] = password

    def delete_password(self, service, username):
        del self.values[(service, username)]


class CredentialTests(TestCase):
    def test_key_is_saved_loaded_and_deleted_without_returning_from_storage(self):
        backend = FakeKeyring()
        with patch.object(credentials, "_keyring_module", return_value=backend):
            credentials.save_openai_api_key("  sk-test-private  ")
            self.assertEqual(credentials.load_openai_api_key(), "sk-test-private")
            credentials.delete_openai_api_key()
            self.assertIsNone(credentials.load_openai_api_key())

    def test_deleting_missing_key_is_safe(self):
        backend = FakeKeyring()
        with patch.object(credentials, "_keyring_module", return_value=backend):
            credentials.delete_openai_api_key()
            self.assertIsNone(credentials.load_openai_api_key())

    def test_gemini_key_uses_separate_credential_entry(self):
        backend = FakeKeyring()
        with patch.object(credentials, "_keyring_module", return_value=backend):
            credentials.save_gemini_api_key("AIza-test-key")
            self.assertEqual(credentials.load_gemini_api_key(), "AIza-test-key")
            self.assertIsNone(credentials.load_openai_api_key())
            credentials.delete_gemini_api_key()
            self.assertIsNone(credentials.load_gemini_api_key())


if __name__ == "__main__":
    import unittest
    unittest.main()
