# ASCII Saver V120 (0.120.0) | Artwork, displays and Windows playback

- Choose a graphic on the new Artwork page, preview it, then apply it as the default or to a specific display. Each display can also have its own background color.
- Select and move parts of a drawing with the mouse or keyboard. Brush strokes now reach the edge of the grid without shifting characters.
- Fix black Photo to ASCII previews and let you select and delete a saved style even when it matches a built-in preset.
- Preview effects without changing your selection or playlist order in the redesigned Effect Library and Playlist Editor.
- Fix Windows playback from Settings and after idle, show the sidebar on startup when space allows, and clarify the English and Slovak installer text.
- Verify signed updates on Windows and per-user Linux installations. System packages still update through the package manager.

## Editing artwork

On the canvas, choose **Select & Move** and drag a rectangle. Drag inside the selection to move it, or use the arrow keys to nudge it. Press Escape to cancel a drag. Undo restores the previous drawing.

Saving a new drawing or converting a photo adds it to your library. It does not replace the artwork on your displays. Select the destination and choose **Apply** when you are ready. Reset a display's background to use the shared color again.

## Updating

If you installed the original Windows 0.119.0 release, run the new Windows installer once to get the updater. Your artwork and preferences are preserved. Future updates can install when you close Settings, or you can choose to install and restart. Save your edits first.

The updater verifies the Ed25519 signature on `SHA256SUMS` and checks the downloaded file against that manifest. This is separate from Windows Authenticode signing. Linux source upgrades may need build tools if native components change.
