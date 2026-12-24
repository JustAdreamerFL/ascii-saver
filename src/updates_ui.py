"""Updates group for the Preferences Tools page.

The layout follows the nonsteam games updater screen. An expander carries
the current version and the state of the last check, a switch controls the
automatic startup check, and one action row holds either the check button or
the install button, never both. This build only updates a user-local
installation. Other builds show one row explaining how they are updated.
"""
from __future__ import annotations

import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk

import updater
from adwaita_ui import make_group
from build_info import BUILD_VERSION
from update_prefs import AVAILABLE, FAILED, UP_TO_DATE, UpdateSettings
from i18n import _


class UpdatesUiMixin:

    def _layout_updates(self, tools_box) -> None:
        group = make_group(_("Updates"))
        self.updates_group = group
        self.updates_expander = Adw.ExpanderRow(
            title=_("Version {version}").format(version=BUILD_VERSION), subtitle=_("Not checked yet")
        )
        self.update_auto_row = Adw.SwitchRow(
            title=_("Check for updates automatically"),
            subtitle=_("Download updates at startup and install them when you close the app."),
        )
        self.update_row = Adw.ActionRow(title=_("Check for updates"))
        self.update_spinner = Gtk.Spinner()
        self.update_spinner.set_visible(False)
        self.update_row.set_use_markup(False)
        self.updates_expander.set_use_markup(False)
        self.update_spinner.set_valign(Gtk.Align.CENTER)
        self.update_button = Gtk.Button(label=_("Check now"))
        self.update_button.set_valign(Gtk.Align.CENTER)
        self._download_offer = False
        self.update_button.connect("clicked", lambda _button: self._start_update_check(self._download_offer))
        self.install_button = Gtk.Button(label=_("Install and restart"))
        self.install_button.set_valign(Gtk.Align.CENTER)
        self.install_button.set_visible(False)
        self.install_button.add_css_class("suggested-action")
        self.install_button.connect("clicked", lambda _button: self._install_update())
        self.update_row.add_suffix(self.update_spinner)
        self.update_row.add_suffix(self.update_button)
        self.update_row.add_suffix(self.install_button)
        self.updates_expander.add_row(self.update_auto_row)
        self.updates_expander.add_row(self.update_row)
        group.add(self.updates_expander)
        self.update_managed_row = Adw.ActionRow(title=_("This build does not update itself"))
        self.update_managed_row.set_visible(False)
        group.add(self.update_managed_row)
        tools_box.append(group)
        self._update_check_busy = False
        self._bind_updates()
        self._render_updates()

    def _bind_updates(self) -> None:
        found = updater.availability()
        self._updates_availability = found
        if found.ready:
            settings = UpdateSettings.load()
            if updater.WINDOWS:
                failed = updater.state_dir() / "apply-failed"
                if failed.exists():
                    settings.record(FAILED, settings.offered_version, _("Installation failed. Try again or check the update log."))
                elif settings.offered_version and not updater.is_newer(settings.offered_version, updater.current_version(found.root)):
                    settings.record(UP_TO_DATE, updater.current_version(found.root))
            # Set the switch before connecting, so writing the stored value
            # back does not look like a user action.
            self.update_auto_row.set_active(settings.auto)

            def auto_changed(row, _pspec):
                try:
                    UpdateSettings.load().set_auto(row.get_active())
                except OSError as error:
                    self._notice(_("Could not save update preference: {error}").format(error=error), error=True)

            self.update_auto_row.connect("notify::active", auto_changed)
            return
        self.updates_expander.set_visible(False)
        self.update_managed_row.set_visible(True)
        self.update_managed_row.set_subtitle(self._unsupported_update_text(found.reason))

    @staticmethod
    def _unsupported_update_text(reason: str | None) -> str:
        if reason == updater.FLATPAK:
            return _("Updates are managed by Flatpak. Use your software center or flatpak update.")
        if reason == updater.PACKAGE_MANAGER:
            return _(
                "This copy was installed by your package manager. "
                "Update it there, or run install-online.sh."
            )
        if reason == updater.DEVELOPMENT:
            return _(
                "Development builds do not update themselves. "
                "Update the source and rebuild with install-dev.sh."
            )
        return _(
            "This build is not a user-local installation, so it cannot update itself. "
            "Install with install-online.sh to enable updates."
        )

    def _notice(self, message: str, error: bool = False) -> None:
        toast_overlay = getattr(self, "toast_overlay", None)
        if toast_overlay is not None and not getattr(self, "_closed", True):
            toast_overlay.add_toast(Adw.Toast.new(message[:350]))

    def _start_update_check(self, download=False, *, background=False) -> None:
        if self._update_check_busy or getattr(self, "_updates_availability", None) is None:
            return
        if not self._updates_availability.ready:
            return
        self._update_check_busy = True
        self.update_spinner.set_visible(True)
        self.update_spinner.start()
        self.update_auto_row.set_sensitive(False)
        self.update_button.set_sensitive(False)
        self.install_button.set_sensitive(False)
        if not background:
            self.updates_expander.set_expanded(True)
        self.updates_expander.set_subtitle(_("Checking for updates..."))
        self.update_row.set_subtitle("")

        def worker() -> None:
            try:
                report = updater.check_now(stage=download, progress=self._update_progress)
            except Exception as error:
                report = updater.Report(
                    FAILED, BUILD_VERSION, message=_("update check failed: {error}").format(error=error)
                )

            def finished() -> bool:
                self._update_check_busy = False
                if getattr(self, "_closed", False):
                    return GLib.SOURCE_REMOVE
                self.update_spinner.stop()
                self.update_spinner.set_visible(False)
                self.update_auto_row.set_sensitive(True)
                self.update_button.set_sensitive(True)
                self.install_button.set_sensitive(True)
                self.updates_expander.set_title(_("Version {version}").format(version=report.current))
                self._render_updates()
                return GLib.SOURCE_REMOVE

            GLib.idle_add(finished)

        threading.Thread(target=worker, daemon=True).start()

    def _update_progress(self, received, total):
        def show():
            if self._update_check_busy and not self._closed:
                text = _("Downloading update…")
                if total:
                    text += f" {received * 100 // total}%"
                self.updates_expander.set_subtitle(text)
            return GLib.SOURCE_REMOVE
        GLib.idle_add(show)

    def _render_updates(self) -> None:
        found = getattr(self, "_updates_availability", None)
        if found is None or not found.ready:
            return
        self.updates_expander.set_title(_("Version {version}").format(version=updater.current_version(found.root)))
        settings = UpdateSettings.load()
        pending = updater.pending_version()
        # One action per row. While an update waits, the check button gives
        # way to the install button instead of sitting next to it.
        self._download_offer = bool(not pending and settings.last_result == AVAILABLE
                                    and settings.offered_version and updater.is_newer(
                                        settings.offered_version, updater.current_version(found.root)))
        self.update_button.set_label(_("Download") if self._download_offer else _("Check now"))
        self.update_button.set_visible(pending is None)
        self.install_button.set_visible(pending is not None)
        if pending is not None:
            self.updates_expander.set_subtitle(_("Version {version} is available").format(version=pending))
            self.update_row.set_title(_("Install update"))
            self.update_row.set_subtitle(_("Installs when the app closes.") if settings.last_result != FAILED
                                         else _("Installation failed. Try again or check the update log."))
            self.updates_expander.set_expanded(True)
            return
        self.update_row.set_title(_("Download update") if self._download_offer else _("Check for updates"))
        self.update_row.set_subtitle("")
        if settings.last_result == UP_TO_DATE:
            state = _("Current version")
        elif settings.last_result == AVAILABLE:
            if settings.offered_version:
                state = _("Version {version} is available").format(version=settings.offered_version)
            else:
                state = _("An update is available")
        elif settings.last_result == FAILED:
            state = settings.message or _("The last check failed")
        else:
            state = _("Not checked yet")
        self.updates_expander.set_subtitle(state)

    def _install_update(self) -> None:
        if self._update_check_busy:
            return
        editor = getattr(self, "playlist_editor", None)
        if (getattr(self, "_pending_changes", False) or self.library_unsaved_banner.get_reveal_child()
                or (editor and editor.draft_bar.get_revealed())
                or any(w.get_transient_for() == self and w.get_visible() for w in Gtk.Window.list_toplevels())):
            self._notice(
                _("Save or discard your Preferences changes before installing the update."),
                error=True,
            )
            return
        try:
            updater.request_install_and_restart()
            self._update_restarting = True
        except Exception as error:
            self._notice(_("Could not start the update: {error}").format(error=error), error=True)
            return
        # The running process cannot replace its own files. The detached
        # helper waits for this process to exit, applies the staged update
        # and starts the new version.
        application = self.get_application()
        if application is not None:
            application.quit()
        else:
            self.close()

    def _check_updates_in_background(self) -> bool:
        if getattr(self, "_closed", True) or not updater.auto_check_due():
            return GLib.SOURCE_REMOVE

        if not (updater.state_dir() / "apply-failed").exists():
            self._start_update_check(True, background=True)
        return GLib.SOURCE_REMOVE

    def _apply_update_on_close(self):
        if getattr(self, "_update_restarting", False):
            return
        try:
            updater.install_on_exit()
        except Exception as error:
            updater.CappedLog(updater.state_dir()).write("ERROR", str(error))
