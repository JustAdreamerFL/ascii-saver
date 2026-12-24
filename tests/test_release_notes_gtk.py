"""Exercise the two entry points with an isolated settings directory."""
import unittest
import test_gallery_hig_gtk as gallery
from build_info import BUILD_VERSION


class ReleaseTests(gallery.GalleryHarness, unittest.TestCase):
    application_id = "org.example.AsciiSaverReleaseTest"

    def test_banner_and_menu_show_the_same_release(self):
        w = self.win
        self.assertFalse(w.release_banner.get_revealed())
        w.show_section("home")
        self.assertTrue(w.release_banner.get_revealed())
        w.release_banner.emit("button-clicked")
        gallery.settle()
        dialog = w.get_visible_dialog()
        self.assertFalse(w.release_banner.get_revealed())
        self.assertEqual((self.config.parent / "seen-release").read_text().strip(), BUILD_VERSION)
        widgets = list(gallery.descendants(dialog))
        text = " ".join(i.get_text() for i in widgets if isinstance(i, gallery.Gtk.Label))
        self.assertIn(BUILD_VERSION, text)
        self.assertNotIn("donat", text.lower())
        self.assertEqual([i.get_uri() for i in widgets if isinstance(i, gallery.Gtk.LinkButton)],
                         [f"https://github.com/JustAdreamerFL/ascii-saver/releases/tag/v{BUILD_VERSION}"])
        dialog.close()
        gallery.settle(400)
        w.close()
        other = self.app._ensure_window()
        self.addCleanup(other.close)
        other.show_section("home")
        self.assertFalse(other.release_banner.get_revealed())
        self.app.activate_action("release-notes", None)
        gallery.settle()
        self.assertIsNotNone(other.get_visible_dialog())
        other.get_visible_dialog().close()
        gallery.settle(400)

    def test_an_older_version_is_not_a_dismissal(self):
        self.win.close()
        (self.config.parent / "seen-release").write_text("0.1.0")
        w = self.app._ensure_window()
        self.addCleanup(w.close)
        w.show_section("home")
        self.assertTrue(w.release_banner.get_revealed())
        w.show_section("artwork")
        self.assertFalse(w.release_banner.get_revealed())
