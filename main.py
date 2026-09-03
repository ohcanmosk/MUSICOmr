# main file of the app
# MUSICOmr class is the main class of the app

# Kivy imports
from kivy.lang import Builder
from kivy.clock import Clock
from kivy.animation import Animation
from kivy.factory import Factory
from kivy.properties import NumericProperty, ObjectProperty
from kivymd.app import MDApp
from kivy.uix.screenmanager import Screen
from kivymd.uix.label import MDLabel
from kivymd.uix.button import MDIconButton, MDFloatingActionButtonSpeedDial
from kivymd.uix.button.button import (
    MDFloatingBottomButton,
    MDFloatingLabel,
    MDFloatingRootButton,
)
from kivymd.uix.boxlayout import MDBoxLayout
from kivymd.uix.dialog import MDDialog
from kivymd.uix.button import MDFlatButton
from kivymd.uix.menu import MDDropdownMenu
from kivymd.uix.textfield import MDTextField
from kivy.core.window import Window
from kivy.utils import platform
from kivymd.toast import toast
from kivy.metrics import dp, sp
from kivy.uix.recycleview import RecycleView
from kivy.graphics.texture import Texture
from kivy.uix.image import Image
from kivy.utils import get_color_from_hex
from kivymd.uix.slider import MDSlider
from kivymd.utils.set_bars_colors import set_bars_colors

# Built-in imports
from threading import Thread
from concurrent.futures import ThreadPoolExecutor
import os
from datetime import datetime
from time import perf_counter
from collections import deque
from itertools import zip_longest
from pathlib import Path

# Own imports
from homr.main import download_weights, homr, check_for_missing_models
from homr.relieur import merge_xmls
from homr.simple_logging import eprint
from validation.rate_validation_result import rate_folder
from globals import APP_PATH, XML_PATH, IMAGE_PATH, MODEL_STORAGE, appdata, APP_STORAGE
from utils import get_sys_theme, safe_filename, pdf_to_img, downscale_cv2, thumb_path_for
from play_score import prepare_and_play
from webview_player import close_player, is_player_open

# Carpeta temporal donde se arma el reproductor (player.html + data + imagenes)
PLAYER_WORK = os.path.join(APP_STORAGE, "player")
# Carpeta donde se guardan las imagenes/coordenadas de cada partitura.
# IMPORTANTE: va SEPARADA de XML_PATH. La lista de la pantalla Home muestra el
# contenido de XML_PATH, asi que cualquier archivo auxiliar guardado ahi aparece
# como si fuera un documento mas.
PLAYER_ASSETS = os.path.join(APP_STORAGE, "player_assets")

if platform == "android":
    from androidstorage4kivy import SharedStorage, ShareSheet  # type: ignore
    from jnius import autoclass  # type: ignore
    from android.activity import bind as activity_bind  # type: ignore
    from android_document_scanner import document_scan_result, start_document_scan

    Intent = autoclass("android.content.Intent")
    PythonActivity = autoclass("org.kivy.android.PythonActivity")
    BufferedInputStream = autoclass("java.io.BufferedInputStream")
    activity = PythonActivity.mActivity

else:
    from plyer import filechooser


class AlwaysHintSlider(MDSlider):
    """MDSlider variant that keeps the value hint visible when not dragging."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        Clock.schedule_once(self._show_hint_box)

    def on_active(self, *args):
        super().on_active(*args)
        Clock.schedule_once(self._show_hint_box)

    def _show_hint_box(self, *args):
        if self.hint and "hint_box" in self.ids:
            self.ids.hint_box.opacity = 1


class MovableFloatingActionButtonSpeedDial(MDFloatingActionButtonSpeedDial):
    bottom_pad = NumericProperty(0)

    def on_bottom_pad(self, *args):
        self._update_pos_buttons(None, Window.width, Window.height)
        Clock.schedule_once(self._position_root_button)

    def on_anchor(self, *args):
        Clock.schedule_once(self._position_root_button)

    def on_parent(self, *args):
        if self.parent:
            self.parent.bind(size=self._position_root_button)
        Clock.schedule_once(self._position_root_button)

    def _position_root_button(self, root_button=None, *args):
        root_buttons = (
            [root_button]
            if isinstance(root_button, MDFloatingRootButton)
            else [widget for widget in self.children if isinstance(widget, MDFloatingRootButton)]
        )
        for root_button in root_buttons:
            root_button.y = dp(20 + self.bottom_pad)
            if self.anchor == "right":
                parent_width = (
                    self.parent.width if self.parent and self.parent.width else Window.width
                )
                root_button.x = parent_width - (root_button.width or dp(56)) - dp(20)

    def set_pos_root_button(self, instance_floating_root_button) -> None:
        def set_pos_root_button(*args):
            self._position_root_button(instance_floating_root_button)

        Clock.schedule_once(set_pos_root_button)

    def open_stack(self, instance_floating_root_button) -> None:
        for widget in self.children:
            if isinstance(widget, MDFloatingLabel):
                Animation.cancel_all(widget)

        if self.state != "open":
            y = 0
            label_position = dp(54)
            bottom_offset = dp(self.bottom_pad)
            anim_buttons_data = {}
            anim_labels_data = {}

            for widget in self.children:
                if isinstance(widget, MDFloatingBottomButton):
                    y += dp(56)
                    widget.y = widget.height + y + bottom_offset
                    if not self._anim_buttons_data:
                        anim_buttons_data[widget] = Animation(
                            opacity=1,
                            d=self.opening_time,
                            t=self.opening_transition,
                        )
                elif isinstance(widget, MDFloatingLabel):
                    label_position += dp(56)
                    if not self._label_pos_y_set:
                        widget.y = label_position + bottom_offset
                        widget.x = Window.width - widget.width - dp(86)
                    if not self._anim_labels_data:
                        anim_labels_data[widget] = Animation(opacity=1, d=self.opening_time)
                elif isinstance(widget, MDFloatingRootButton) and self.root_button_anim:
                    Animation(
                        rotate_value_angle=-45,
                        d=self.opening_time_button_rotation,
                        t=self.opening_transition_button_rotation,
                    ).start(widget)

            if anim_buttons_data:
                self._anim_buttons_data = anim_buttons_data
            if anim_labels_data and not self.hint_animation:
                self._anim_labels_data = anim_labels_data

            self.state = "open"
            self.dispatch("on_open")
            self.do_animation_open_stack(self._anim_buttons_data)
            self.do_animation_open_stack(self._anim_labels_data)
            if not self._label_pos_y_set:
                self._label_pos_y_set = True
        else:
            self.close_stack()


class ClickableLabel(MDLabel):
    handler = ObjectProperty(None)

    def on_touch_up(self, touch):
        if touch.is_touch and self.collide_point(*touch.pos):
            self.handler(None)
            return True
        return super().on_touch_up(touch)


class RenameDialogContent(MDBoxLayout):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.orientation = "vertical"
        self.spacing = "12dp"
        self.padding = "12dp"
        self.size_hint_y = None
        self.height = "80dp"

        self.text_input = MDTextField(
            hint_text="Enter something", id="text_input", mode="rectangle"
        )
        self.add_widget(self.text_input)


Factory.register("AlwaysHintSlider", cls=AlwaysHintSlider)
Factory.register(
    "MovableFloatingActionButtonSpeedDial",
    cls=MovableFloatingActionButtonSpeedDial,
)


# Classes of Screens used by kivy
class LandingPage(Screen):
    def __init__(self, **kw):
        super().__init__(**kw)
        self.app = MDApp.get_running_app()
        self.data = {
            "Scanner": [
                "camera",
                "on_release",
                lambda x: self.app.check_download_assets(scanner=True),
            ],
            "Open File": [
                "file-upload",
                "on_release",
                lambda x: self.app.check_download_assets(file_chooser=True),
            ],
        }

    def on_enter(self):
        # remove all images in the image folder
        image_paths = os.listdir(IMAGE_PATH)
        for path in image_paths:
            os.remove(os.path.join(IMAGE_PATH, path))
            print(f"Removed {path}")

        Clock.schedule_once(self.update_scrollview, 0)

    def update_scrollview(self, *args):
        # Solo los .musicxml son documentos. Cualquier otro archivo que haya quedado
        # en la carpeta (imagenes/coordenadas de versiones anteriores) se limpia,
        # para que no aparezca como si fuera una partitura mas.
        all_files = os.listdir(XML_PATH)
        for name in all_files:
            if name.endswith(".png") or name.endswith(".coords.json"):
                try:
                    os.remove(os.path.join(XML_PATH, name))
                except Exception:
                    pass

        self.files = sorted(f for f in os.listdir(XML_PATH) if f.endswith(".musicxml"))
        text_lables = [os.path.splitext(file)[0] for file in self.files]
        scroll_box = self.ids.scroll_box
        scroll_box.clear_widgets()

        for file, text in zip(self.files, text_lables):
            # Create a horizontal box layout
            row = MDBoxLayout(
                orientation="horizontal",
                size_hint_y=None,
                height=dp(50),
                spacing=10,  # Adjust spacing between label and button
            )

            # El nombre se recorta con puntos suspensivos en vez de envolver.
            # Sin text_size el label no conoce su ancho, envuelve en cuantas
            # lineas haga falta y se desborda fuera de los dp(50) de la fila,
            # pisando visualmente el nombre de los documentos vecinos.
            l_name = ClickableLabel(
                text=text,
                size_hint_x=1,
                size_hint_y=None,
                height=dp(50),
                halign="left",
                valign="center",
                shorten=True,
                shorten_from="right",
                max_lines=2,
                handler=lambda func, path=os.path.join(XML_PATH, file): self.rename_dialog(path),
            )
            # text_size ata el area de texto al tamanio del widget: es lo que
            # habilita halign/valign y el recorte. Se rebindea en cada cambio de
            # tamanio para que siga funcionando al rotar la pantalla.
            l_name.bind(size=lambda w, s: setattr(w, "text_size", s))

            b_delete = MDIconButton(
                icon="delete-outline",
                on_release=lambda func, path=os.path.join(XML_PATH, file): self.confirm_delete(
                    path
                ),
                size_hint_x=None,
                pos_hint={"center_y": 0.5},
                theme_icon_color="Custom",
                icon_color=get_color_from_hex("#D32F2F"),
            )

            b_export = MDIconButton(
                icon="export-variant",
                on_release=lambda func, path=os.path.join(XML_PATH, file): self.export_file(path),
                size_hint_x=None,
                pos_hint={"center_y": 0.5},
                theme_icon_color="Custom",
                icon_color=self.app.theme_cls.text_color,
            )

            # Exporta/comparte las imagenes + JSON de compases (geom-v15 y
            # cv-extractor) de esta partitura, para poder diagnosticar bugs de
            # deteccion de compases fuera del dispositivo (ver
            # MUSICOmr.export_diagnostics). Se pinta VIOLETA solo si ya hay
            # imagenes de pagina guardadas (se generan solas al terminar de
            # escanear, no hace falta abrir ningun reproductor); si todavia no
            # hay nada que reportar queda GRIS.
            diag_ready = self.app.diagnostics_ready(os.path.join(XML_PATH, file))
            b_diag = MDIconButton(
                icon="alert-circle-outline",
                on_release=lambda func, path=os.path.join(XML_PATH, file): self.app.export_diagnostics(path),
                size_hint_x=None,
                pos_hint={"center_y": 0.5},
                theme_icon_color="Custom",
                icon_color=(0.6, 0.4, 0.9, 1) if diag_ready else (0.45, 0.45, 0.45, 1),
            )

            b_play = MDIconButton(
                icon="music-note",
                on_release=lambda func, path=os.path.join(XML_PATH, file): self.app.play_file(path),
                size_hint_x=None,
                pos_hint={"center_y": 0.5},
                theme_icon_color="Custom",
                icon_color=self.app.theme_cls.primary_color,
            )

            # NOTA: aca habia un segundo boton de reproducir (celeste) que forzaba
            # el detector de compases alternativo (OpenCV). Se saco de la interfaz
            # porque, medido sobre una partitura completa, ambos metodos detectan
            # exactamente los mismos compases por sistema y coinciden al pixel en
            # horizontal (difieren solo en el alto de la caja resaltada), asi que
            # ocupaba una columna sin aportar nada. El detector alternativo SIGUE
            # existiendo (measure_extractor_cv.py + play_file_cv) y ahora se usa
            # solo cuando hace falta: play_score.prepare_and_play cae en el
            # automaticamente si homr no dejo coordenadas.

            row.add_widget(l_name)
            row.add_widget(b_play)
            row.add_widget(b_export)
            row.add_widget(b_diag)
            row.add_widget(b_delete)
            scroll_box.add_widget(row)  # Add row instead of individual widgets

    def rename_dialog(self, path):
        self.dialog_rename = MDDialog(
            title="Rename file",
            type="custom",
            content_cls=RenameDialogContent(),
            buttons=[
                MDFlatButton(text="CANCEL", on_release=lambda dt: self.dialog_delete.dismiss()),
                MDFlatButton(text="CONFIRM", on_release=lambda func: self.rename(path)),
            ],
        )
        self.dialog_rename.open()

    def rename(self, path):
        music_title = safe_filename(str(self.dialog_rename.content_cls.text_input.text))
        if music_title:
            new_path = os.path.join(XML_PATH, f"{music_title}.musicxml")
            if not os.path.exists(new_path):
                print(f"Renamed {path}")
                os.rename(path, new_path)
        Clock.schedule_once(lambda dt: self.dialog_rename.dismiss())
        Clock.schedule_once(self.update_scrollview, 0)

    def export_file(self, path: str, btn=None):
        """
        Save a file to Android External Storage
        Args:
            musicxml(bool): export as musicxml
            idx(int): index of the element in self.files

            Returns:
                None
        """
        # export (.musicxml)
        print(f"Trying to export {path}")
        if platform == "android":
            self.share_file(path)
        else:
            print("Exporting is not implemented on Desktop")

    def share_file(self, path: str):
        """
        Share a file from a file path using android share sheets.
        Based on https://github.com/Android-for-Python/share_send_example/
        Args:
            path(str): path to file located in app storage.
        """
        uri = SharedStorage().copy_to_shared(path)
        ShareSheet().share_file(uri)

    def confirm_delete(self, path: str):
        """
        creates a special pop-up with two buttons; one is bound to delete an element in the scrollview, the other to cancel
        Args:
            idx(int): index of the element that we want to be deleted
        """
        print(f"Trying to delete {path}")
        self.dialog_delete = MDDialog(
            text="Are you sure you want to delete this scan? This cannot be undone.",
            buttons=[
                MDFlatButton(text="CANCEL", on_release=lambda dt: self.dialog_delete.dismiss()),
                MDFlatButton(text="CONFIRM", on_release=lambda func: self.delete_element(path)),
            ],
        )
        self.dialog_delete.open()

    def delete_element(self, path: str):
        """
        Deletes a certain element of the scrollview
        Args:
            index(int): index of the element in the scrollview that should be deleted

        Deja rastro en diagnostics_debug.log (ver MUSICOmr._diag_log) de cada
        paso: antes esto usaba shutil.rmtree(..., ignore_errors=True), que
        traga CUALQUIER error de borrado en silencio -- si la carpeta de
        player_assets no se pudo borrar (permisos, archivo en uso, lo que
        sea), no habia forma de enterarse, y un re-escaneo posterior con el
        mismo nombre podia terminar mezclado con archivos viejos que
        sobrevivieron. Ahora se loguea y se confirma explicitamente que la
        carpeta quedo borrada.
        """
        stem = os.path.splitext(os.path.basename(path))[0]
        assets = os.path.join(APP_STORAGE, "player_assets", stem)
        self.app._diag_log(f"DELETE: borrando musicxml {path}")
        try:
            os.remove(path)
            self.app._diag_log("DELETE: os.remove del musicxml OK")
        except Exception as e:
            self.app._diag_log(f"DELETE: os.remove del musicxml FALLO: {e}")
            self.dialog_delete.dismiss()
            self.app.show_info(text=f"No se pudo borrar el archivo:\n{e}", title="Error")
            return

        try:
            import shutil as _sh
            if os.path.isdir(assets):
                _sh.rmtree(assets, ignore_errors=False)
                still_there = os.path.isdir(assets)
                self.app._diag_log(
                    f"DELETE: rmtree de {assets} -> "
                    + ("SIGUE EXISTIENDO (no se borro)" if still_there else "borrada OK")
                )
            else:
                self.app._diag_log(f"DELETE: {assets} no existia, nada que borrar")
        except Exception as e:
            self.app._diag_log(f"DELETE: rmtree de {assets} FALLO: {e}")
        self.dialog_delete.dismiss()
        self.update_scrollview()


class ProgressPage(Screen):
    def __init__(self, **kw):
        super().__init__(**kw)
        self.app = MDApp.get_running_app()

    def on_enter(self):
        # Por defecto, el nombre del archivo cargado (vacio si vino del escaner).
        self.ids.title.text = getattr(self.app, "suggested_title", "") or ""

    def update_progress_bar(self):
        """
        Update the progress bar used while running homr
        """
        self.update_progress_event = Clock.schedule_interval(
            lambda dt: self._update_progress_bar_status(), 0.1
        )

    def _update_progress_bar_status(self):
        # Update the UI
        page_info = getattr(self.app, "page_info", None)
        progress = float(appdata.homr_progress)

        if page_info and page_info[1] > 1:
            current, total = page_info
            # homr informa el avance DE LA PAGINA actual; lo convertimos en avance
            # global para que la barra no vuelva atras en cada pagina nueva.
            progress = ((current - 1) + progress / 100.0) / total * 100.0
            self.ids.progress_label.text = "{} · Página {}/{}".format(
                appdata.homr_state, current, total
            )
        else:
            self.ids.progress_label.text = str(appdata.homr_state)

        self.ids.progress_bar.value = int(progress)

        # Check if the thread is finished
        if self.app.homr_future.done():
            # Stop the scheduled updates
            Clock.unschedule(self.update_progress_event)
            self.app.page_info = None
            if self.app.homr_future.result()[0]:
                self.app.show_info(text=self.app.homr_future.result()[1])
            Clock.schedule_once(lambda dt: self.app.change_screen("landing"))


class SettingsPage(Screen):
    def on_leave(self):
        self.get_settings()

    def get_settings(self):
        """
        Gets the settings (number of threads) and saves them to a json.
        """
        num_threads = self.ids.slider_threads.value
        if appdata.threads != num_threads:
            appdata.settings_changed = True
        else:
            appdata.settings_changed = False

        appdata.threads = int(num_threads)
        appdata.save_settings()

    def verify_homr(self):
        app = MDApp.get_running_app()
        self.get_settings()
        appdata.save_settings()
        need_download = app.check_download_assets(file_chooser=False, validation=True)
        if not need_download:
            app.start_inference(
                path_to_images=["test_data/entertainer/entertainer.png"],
                out_paths=["test_data/entertainer/entertainer.musicxml"],
                verify=True,
            )

    def confirm_delete_models(self):
        if os.listdir(MODEL_STORAGE):
            self.confirm = MDDialog(
                text="Are you sure you want to delete all models. This requires you to redownload all of them.",
                buttons=[
                    MDFlatButton(
                        id="cancel",
                        text="CANCEL",
                        on_release=lambda dt: self.confirm.dismiss(),
                    ),
                    MDFlatButton(
                        text="DELETE",
                        on_release=lambda dt: self.delete_models(),
                    ),
                ],
            )
            self.confirm.open()

        else:
            app = MDApp.get_running_app()
            app.show_toast(f"No models downloaded")

    def delete_models(self):
        self.confirm.dismiss()
        app = MDApp.get_running_app()
        models = os.listdir(MODEL_STORAGE)
        for model in models:
            os.remove(os.path.join(MODEL_STORAGE, model))
            eprint(f"Deleted {model}")

        app.show_toast(f"Models deleted")


class OSSLicensePage(Screen):
    pass


class LicensePage(Screen):
    pass


class PrivacyPolicyPage(Screen):
    pass


class LicensePageButton(Screen):
    def agree_license(self):
        """Function that is triggered when the user agreed to the license"""
        app = MDApp.get_running_app()
        app.change_screen("privacypolicypagebutton")


class PrivacyPolicyPageButton(Screen):
    def agree_license(self):
        """Function that is triggered when the user agreed to the privacy policy"""
        app = MDApp.get_running_app()
        appdata.agreed = True
        appdata.save_settings()
        app.change_screen("landing")


class DownloadPage(Screen):
    def __init__(self, **kw):
        super().__init__(**kw)
        self.app = MDApp.get_running_app()

    def update_download_bar(self, scanner, file_chooser):
        """
        Start the periodic update of the progress bar.
        """
        # Schedule the update function to run 10 times per second
        self.update_download_event = Clock.schedule_interval(
            lambda dt: self._update_download_bar_status(scanner, file_chooser), 0.1
        )

    def _update_download_bar_status(self, scanner, file_chooser):
        # Update the UI
        self.ids.download_bar.value = int(appdata.download_progress)
        self.ids.download_label.text = str(appdata.downloaded_assets)

        # Check if the thread is finished
        if self.app.future.done():
            # Stop the scheduled updates
            Clock.unschedule(self.update_download_event)
            if self.app.future.result()[0]:
                self.app.show_info(text=self.app.future.result()[1], title="Error")
                Clock.schedule_once(lambda dt: self.app.change_screen("landing"))
            elif scanner:
                # Se vuelve al menu ANTES de abrir el escaner/selector: si el
                # usuario los cancela sin elegir nada, vuelve a la app y esta
                # pantalla ya no tiene nada que mostrar ni boton para salir,
                # asi que quedaba atrapado y habia que cerrar la app entera.
                self.app.change_screen("landing")
                if platform == "android":
                    start_document_scan()
                else:
                    # self.pick_file() no existe: pick_file vive en la app, no
                    # en esta pantalla.
                    self.app.pick_file()

            elif file_chooser:
                self.app.change_screen("landing")
                self.app.pick_file()
            else:
                self.app.change_screen("settings")


class EditFilePage(Screen):
    def __init__(self, **kw):
        super().__init__(**kw)
        self.app = MDApp.get_running_app()
        self.imgs_to_display = []
        self.data = {
            "Scanner": [
                "camera",
                "on_release",
                lambda x: self.app.check_download_assets(scanner=True),
            ],
            "Open File": [
                "file-upload",
                "on_release",
                lambda x: self.app.check_download_assets(file_chooser=True),
            ],
        }

    def on_leave(self, *args):
        self.imgs_to_display = []
        self.ids.gen_xml.close_stack()
        self.ids.image_box.clear_widgets()
        return super().on_leave(*args)

    def delete_image(self, img_idx):
        print(f"Deleting image {img_idx} form {self.imgs_to_display}")
        del self.imgs_to_display[img_idx]
        if not self.imgs_to_display:
            self.app.change_screen("landing")
        else:
            self.app.show_toast(f"Deleted Image {img_idx + 1}")
        self.ids.image_box.remove_widget(self.ids.image_box.slides[img_idx])

    def _display_imgs(self, paths):
        """
        Internal method that actually performs the UI updates.

        Los widgets se crean todos de una (asi imgs_to_display y las posiciones
        en image_box quedan alineadas desde el principio, que es de lo que
        depende delete_image), pero las texturas se van cargando de a poco: con
        un PDF de 100 hojas, decodificar y subir 100 texturas en una sola pasada
        deja la app clavada varios segundos.
        """
        pendientes = []
        for path in paths:
            self.imgs_to_display.append(path)
            img_widget = Image(fit_mode="contain")
            self.ids.image_box.add_widget(img_widget)
            pendientes.append((img_widget, path))
        self._cargar_texturas(pendientes)

    def _cargar_texturas(self, pendientes, por_frame=2):
        """Carga las miniaturas de a lotes, cediendo el hilo entre uno y otro."""
        if not pendientes:
            return
        for img_widget, path in pendientes[:por_frame]:
            try:
                # La miniatura la deja pdf_to_img en la misma pasada del render.
                # Si no existe (documento escaneado, imagen suelta) se cae al
                # original reescalado, que es lo que se hacia siempre.
                miniatura = thumb_path_for(path)
                if os.path.exists(miniatura):
                    buf, _, text_res = downscale_cv2(miniatura, 1.0)
                else:
                    buf, _, text_res = downscale_cv2(path, 0.25)
                texture = Texture.create(size=text_res, colorfmt="rgb")
                texture.blit_buffer(buf, colorfmt="rgb", bufferfmt="ubyte")
                img_widget.texture = texture
            except Exception as e:
                eprint(f"No se pudo previsualizar {path}: {e}")

        resto = pendientes[por_frame:]
        if resto:
            Clock.schedule_once(lambda dt: self._cargar_texturas(resto, por_frame), 0)


class License(RecycleView):
    # shows the license using a recycling view widget for better performance
    def __init__(self, **kwargs):
        super(License, self).__init__(**kwargs)
        self.dark_mode = get_sys_theme() == "Dark"

        def estimate_height(text, font_size=10, width=300):
            # Very rough estimate: average characters per line
            avg_char_width = font_size * 0.6
            approx_chars_per_line = width / avg_char_width
            lines = max(1, int(len(text) / approx_chars_per_line) + 1)
            line_height = sp(font_size) * 0.9
            return int(lines * line_height)

        with open(os.path.join(APP_PATH, "license_text.txt"), "r", encoding="utf-8") as file:
            lines = [line.rstrip("\n") for line in file]  # only remove trailing newline

        self.data = [
            {
                "text": line,
                "size": (None, estimate_height(line)),
                "color": (1, 1, 1, 1) if self.dark_mode else (0, 0, 0, 1),
            }
            for line in lines
        ]


class OSS_Licenses(RecycleView):
    # shows the open source licenses using a recycling view widget for better performance
    def __init__(self, **kwargs):
        super(OSS_Licenses, self).__init__(**kwargs)
        self.dark_mode = get_sys_theme() == "Dark"

        def estimate_height(text, font_size=10, width=300):
            # Very rough estimate: average characters per line
            avg_char_width = font_size * 0.6
            approx_chars_per_line = width / avg_char_width
            lines = max(1, int(len(text) / approx_chars_per_line) + 1)
            line_height = sp(font_size) * 0.9
            return int(lines * line_height)

        with open(os.path.join(APP_PATH, "oss_licenses.txt"), "r", encoding="utf-8") as file:
            lines = [line.rstrip("\n") for line in file]  # only remove trailing newline

        self.data = [
            {
                "text": line,
                "size": (None, estimate_height(line)),
                "color": (1, 1, 1, 1) if self.dark_mode else (0, 0, 0, 1),
            }
            for line in lines
        ]


class PrivacyPolicy(RecycleView):
    # shows the privacy policy using a recycling view widget for better performance
    def __init__(self, **kwargs):
        super(PrivacyPolicy, self).__init__(**kwargs)
        self.dark_mode = get_sys_theme() == "Dark"

        def estimate_height(text, font_size=10, width=300):
            # Very rough estimate: average characters per line
            avg_char_width = font_size * 0.6
            approx_chars_per_line = width / avg_char_width
            lines = max(1, int(len(text) / approx_chars_per_line) + 1)
            line_height = sp(font_size) * 0.9
            return int(lines * line_height)

        with open(os.path.join(APP_PATH, "privacy_policy.txt"), "r", encoding="utf-8") as file:
            lines = [line.rstrip("\n") for line in file]  # only remove trailing newline
        self.data = [
            {
                "text": line,
                "size": (None, estimate_height(line)),
                "color": (1, 1, 1, 1) if self.dark_mode else (0, 0, 0, 1),
            }
            for line in lines
        ]


# App class
class MUSICOmr(MDApp):
    # Titulo sugerido para la pantalla de progreso: nombre del archivo cargado.
    # Queda vacio cuando el documento viene del escaner (no hay archivo de origen).
    suggested_title = ""
    # (pagina_actual, total_paginas) mientras corre el OMR; None si no aplica.
    page_info = None

    # Setup methods
    def build(self):
        self.setup()
        # set the app size to a phone size if on windows
        if platform == "win" or platform == "linux":
            Window.size = (350, 680)

        # load the file
        self.sm = Builder.load_file("main.kv")

        self.menu = MDDropdownMenu(
            items=[
                {
                    "viewclass": "OneLineListItem",
                    "text": "License",
                    "height": dp(48),
                    "on_release": lambda x="licensepage": self.change_screen(x),
                },
                {
                    "viewclass": "OneLineListItem",
                    "text": "Privacy Policy",
                    "height": dp(48),
                    "on_release": lambda x="privacypolicypage": self.change_screen(x),
                },
                {
                    "viewclass": "OneLineListItem",
                    "text": "Open-Source Licenses",
                    "height": dp(48),
                    "on_release": lambda x="osslicensepage": self.change_screen(x),
                },
            ]
        )
        # if the user hasn't agreed to the license
        if not appdata.agreed:
            # show him the screen
            self.sm.current = "licensepagebutton"

        return self.sm

    def setup(self):
        """
        Initializes all the attributes of the class needed
        """
        self.title = "MUSICOmr"
        self.appdata = appdata

        # widgets
        self.last_screens = deque(maxlen=4)
        self.previous_screen = None
        # Pantallas desde las que el boton "atras" puede volver. "downloadpage"
        # esta incluida a proposito: sin ella el back button no hacia NADA ahi
        # (ver switch_to_previous_screen) y, como esa pantalla tampoco tiene
        # boton propio de salida, la unica forma de salir era cerrar la app.
        # "progress" queda afuera adrede: no conviene abandonar una
        # transcripcion a medias con el back button.
        self.returnables = [
            "landing",
            "settings",
            "osslicensepage",
            "licensepage",
            "privacypolicypage",
            "edit_file",
            "downloadpage",
        ]

        # themes
        self.theme_cls.primary_palette = "Orange"
        self.theme_cls.primary_hue = "300"
        self.theme_cls.theme_style = get_sys_theme()
        self.theme_cls.material_style = "M3"
        if platform == "android":
            self.bottom_pad = self.nav_bar_height_dp()
            set_bars_colors(
                self.theme_cls.primary_color,  # status bar color
                self.theme_cls.primary_color,  # navigation bar color
                "Dark" if self.theme_cls.theme_style == "Light" else "Light",
            )
        else:
            self.bottom_pad = 0

    def on_start(self):
        Window.bind(on_keyboard=self.on_custom_back)
        if platform == "android":
            activity_bind(on_activity_result=self.activity_result)
            self._pedir_permiso_notificaciones()
        print("starting")

    def _pedir_permiso_notificaciones(self):
        """
        Pide POST_NOTIFICATIONS (necesario recien desde Android 13).

        El servicio en primer plano que sostiene la transcripcion funciona
        aunque se deniegue, pero su notificacion no se muestra y el usuario se
        queda sin ninguna senal de que hay trabajo en curso. Se pide una sola
        vez al arrancar; si el permiso no existe en esta version de Android, el
        import o la constante fallan y no se hace nada.
        """
        try:
            from android.permissions import Permission, request_permissions  # noqa: PLC0415

            permiso = getattr(Permission, "POST_NOTIFICATIONS", None)
            if permiso is not None:
                request_permissions([permiso])
        except Exception as e:
            eprint(f"No se pudo pedir el permiso de notificaciones: {e}")

    def nav_bar_height_dp(self, offset=0, default=32) -> float:
        """
        Return navigation-bar height in *dp*.
        Otherwise the navigation bar might be overlapping with the buttons on the bottom
        """
        PythonActivity = autoclass("org.kivy.android.PythonActivity")
        activity = PythonActivity.mActivity
        resources = activity.getResources()
        res_id = resources.getIdentifier("navigation_bar_height", "dimen", "android")
        if res_id > 0:
            px = resources.getDimensionPixelSize(res_id)
            density = resources.getDisplayMetrics().density
            return (px / density) + offset
        return dp(default)

    def on_custom_back(self, window, key, scancode, codepoint, modifiers):
        print(f"Key pressed: {key}")  # Should print 27 for back button
        if key == 27:
            # El reproductor se agrega como overlay ENCIMA de toda la UI de Kivy
            # (no es una Screen), asi que la navegacion normal de mas abajo no lo
            # ve ni lo cierra. Si esta abierto, el back button lo cierra a el
            # primero -- asi el usuario siempre tiene una salida aunque el
            # mecanismo de cierre normal (boton "Cerrar" del HTML) falle.
            if is_player_open():
                close_player()
                return True
            self.switch_to_previous_screen()
            return True
        return False

    # UI methods
    def change_screen(self, screen_name, btn=None):
        """
        Change the screen displayed by Kivy
        Args:
            screen_name(str): name of the screen you want to change to
        """
        self.menu.dismiss()

        # record current screen
        if self.sm.current in self.returnables:
            self.last_screens.append(self.sm.current)

        self.previous_screen = self.sm.current

        # set new screen
        self.sm.current = screen_name

    def switch_to_previous_screen(self, btn=None):
        """Switch to the previous screen"""
        if len(self.last_screens) != 0 and self.sm.current in self.returnables:
            self.sm.current = self.last_screens.pop()

    def show_info(self, text: str, title: str = ""):
        """
        show a pop-up with a button; better for longer texts
        Args:
            text(str): Text to display
            title(str): Defaults to empty; if used displays a title in the pop-up
        """
        self.dialog_information = MDDialog(
            title=title,
            text="",
            buttons=[
                MDFlatButton(text="OK", on_release=lambda dt: self.dialog_information.dismiss())
            ],
        )

        self.dialog_information.text = text
        self.dialog_information.title = title
        self.dialog_information.open()

    def show_toast(self, text: str):
        """
        show a simple text message on the bottom
        Args:
            text(str): Text wanted to be displayed
        """
        if platform == "android":
            toast(text=text, length_long=True)
        else:
            toast(text=text)

    def play_file_cv(self, musicxml_path: str):
        """Reproductor con el detector de compases ALTERNATIVO (OpenCV)."""
        self.play_file(musicxml_path, method="cv")

    def _diag_log(self, msg: str):
        """
        Deja un rastro en disco de cada paso del boton de diagnostico,
        escrito y flusheado/fsyncado en el momento (no al final): si la app se
        cierra sola sin mostrar ningun error (sintoma reportado), un toast o
        un dialogo que todavia no llego a pintarse en pantalla no sirve de
        nada -- pero esta linea ya quedo escrita en el archivo ANTES de que
        pase lo que sea que la mata. Lo que falte despues de la ultima linea
        es, por descarte, donde esta el problema.
        """
        try:
            path = os.path.join(APP_STORAGE, "diagnostics_debug.log")
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"{datetime.now().isoformat()} {msg}\n")
                f.flush()
                os.fsync(f.fileno())
        except Exception:
            pass

    def diagnostics_ready(self, musicxml_path: str) -> bool:
        """
        True si ya hay al menos una imagen de pagina guardada para esta
        partitura (se generan solas al terminar de escanear -- ver run_homr,
        seccion "Dejar las imagenes/coordenadas del reproductor" -- asi que NO
        hace falta abrir ningun reproductor primero). Controla si el boton de
        diagnostico se pinta gris o violeta en la lista.
        """
        stem = os.path.splitext(os.path.basename(musicxml_path))[0]
        assets_dir = os.path.join(PLAYER_ASSETS, stem)
        try:
            return any(n.endswith(".png") for n in os.listdir(assets_dir))
        except Exception:
            return False

    def export_diagnostics(self, musicxml_path: str):
        """
        Arma un .zip con las imagenes de cada pagina y los JSON de compases de
        AMBOS metodos (geom-v15 -- pN.coords.json, dejado por homr al
        transcribir -- y cv-extractor -- pN.cv.json, generado aca si todavia
        no existe) para esta partitura, y lo comparte con el share sheet de
        Android.

        Por que: los bugs de deteccion de compases (compases fusionados o
        faltantes) dependen de la imagen exacta que proceso el celular; una
        reconstruccion aproximada (mismo PDF a otro DPI, otra foto/escaneo) NO
        alcanza para ubicar la barra que fallo. Este boton entrega el dato
        exacto sin depender de reproducir el pipeline de ML fuera del
        dispositivo.

        El trabajo pesado (OpenCV sobre cada pagina + comprimir el zip) corre
        en un hilo aparte: si corriera en el hilo de UI, la app se quedaba sin
        responder unos segundos sin ningun aviso, y parecia trabada o cerrada.

        TODO el cuerpo esta envuelto en try/except (aca y en
        _build_diagnostics_zip): una excepcion sin atrapar dentro de un
        threading.Thread comun no queda contenida por Kivy y se llevaba puesta
        toda la app sin mostrar nada en pantalla.
        """
        self._diag_log("01 export_diagnostics: entro")
        try:
            self._diag_log("02 export_diagnostics: chequeando diagnostics_ready")
            if not self.diagnostics_ready(musicxml_path):
                self._diag_log("02b export_diagnostics: not ready, salgo")
                self.show_toast("Todavia no hay imagenes de pagina para esta partitura")
                return
            self._diag_log("03 export_diagnostics: ready=True")

            stem = os.path.splitext(os.path.basename(musicxml_path))[0]
            assets_dir = os.path.join(PLAYER_ASSETS, stem)

            self._diag_log("04 export_diagnostics: voy a mostrar toast")
            self.show_toast("Generando diagnostico...")
            self._diag_log("05 export_diagnostics: toast mostrado, arranco Thread")
            Thread(
                target=self._build_diagnostics_zip,
                args=(musicxml_path, assets_dir, stem),
                daemon=True,
            ).start()
            self._diag_log("06 export_diagnostics: Thread.start() volvio OK")
        except Exception:
            import traceback
            tb = traceback.format_exc()
            self._diag_log(f"EXC export_diagnostics: {tb}")
            eprint(f"export_diagnostics fallo: {tb}")
            self.show_info(text=f"Error al generar el diagnostico:\n{tb[-600:]}", title="Error")

    def _build_diagnostics_zip(self, musicxml_path, assets_dir, stem):
        """Corre en un hilo de background (ver export_diagnostics)."""
        self._diag_log("10 _build_diagnostics_zip: hilo arranco")
        try:
            import zipfile

            try:
                from measure_extractor_cv import extract_measures_cv
                self._diag_log("11 _build_diagnostics_zip: import extract_measures_cv OK")
            except Exception:
                extract_measures_cv = None
                self._diag_log("11b _build_diagnostics_zip: import extract_measures_cv fallo (sigo sin cv)")

            n_pages = n_coords = n_cv = 0
            page_names = sorted(n for n in os.listdir(assets_dir) if n.endswith(".png"))
            self._diag_log(f"12 _build_diagnostics_zip: {len(page_names)} paginas encontradas")
            for name in page_names:
                n_pages += 1
                png_path = os.path.join(assets_dir, name)
                if os.path.exists(os.path.splitext(png_path)[0] + ".coords.json"):
                    n_coords += 1
                cv_json = os.path.splitext(png_path)[0] + ".cv.json"
                # SIEMPRE se regenera (no solo "si no existe"): a diferencia del
                # .coords.json (que exige re-escanear la partitura entera para
                # que homr lo regenere), este es barato -- solo OpenCV sobre la
                # imagen ya guardada -- y si no se refresca, el diagnostico
                # queda mostrando para siempre el resultado de la PRIMERA vez
                # que se toco este boton, sin importar cuantas veces se
                # rebuildee measure_extractor.py despues (bug real: asi se
                # vieron 3 exportaciones seguidas con el .cv.json identico).
                if extract_measures_cv is not None:
                    self._diag_log(f"13 _build_diagnostics_zip: generando cv.json de {name}")
                    try:
                        extract_measures_cv(png_path, cv_json)
                    except Exception as e:
                        self._diag_log(f"13b _build_diagnostics_zip: extract_measures_cv fallo en {name}: {e}")
                        eprint(f"No se pudo generar el cv.json de diagnostico: {e}")
                if os.path.exists(cv_json):
                    n_cv += 1
            self._diag_log(f"14 _build_diagnostics_zip: paginas OK, cv generados={n_cv}")

            diag_dir = os.path.join(APP_STORAGE, "diagnostics")
            zip_path = os.path.join(diag_dir, f"{stem}_diag.zip")
            os.makedirs(diag_dir, exist_ok=True)
            self._diag_log("15 _build_diagnostics_zip: armando zip")
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.write(musicxml_path, arcname=os.path.basename(musicxml_path))
                for name in sorted(os.listdir(assets_dir)):
                    zf.write(os.path.join(assets_dir, name), arcname=name)
            self._diag_log("16 _build_diagnostics_zip: zip listo, programo Clock.schedule_once")

            resumen = f"{n_pages} pag. · geom-v15: {n_coords} · cv-extractor: {n_cv}"
            Clock.schedule_once(lambda dt: self._finish_diagnostics(zip_path, resumen))
            self._diag_log("17 _build_diagnostics_zip: Clock.schedule_once volvio OK (fin del hilo)")
        except Exception:
            import traceback
            tb = traceback.format_exc()
            self._diag_log(f"EXC _build_diagnostics_zip: {tb}")
            eprint(f"_build_diagnostics_zip fallo: {tb}")
            Clock.schedule_once(
                lambda dt: self.show_info(
                    text=f"No se pudo armar el diagnostico:\n{tb[-600:]}", title="Error"
                )
            )

    def _finish_diagnostics(self, zip_path, resumen):
        """Vuelve al hilo de UI (Clock) para el toast/dialogo y el share sheet."""
        self._diag_log("20 _finish_diagnostics: entro (hilo de UI)")
        self.show_toast(f"Diagnostico listo: {resumen}")
        self._diag_log("21 _finish_diagnostics: toast final mostrado")
        if platform == "android":
            try:
                # share_file() vive en LandingPage, no en MUSICOmr: llamar
                # self.share_file() desde esta clase fallaba con
                # AttributeError. Se llama directo a SharedStorage/ShareSheet,
                # importados a nivel de modulo (mismo codigo que usa
                # LandingPage.share_file).
                self._diag_log("22 _finish_diagnostics: voy a compartir")
                uri = SharedStorage().copy_to_shared(zip_path)
                ShareSheet().share_file(uri)
                self._diag_log("23 _finish_diagnostics: share volvio OK")
            except Exception as e:
                import traceback
                self._diag_log(f"EXC _finish_diagnostics/share_file: {traceback.format_exc()}")
                self.show_info(text=f"No se pudo compartir el diagnostico: {e}", title="Error")
        else:
            self.show_info(
                text=f"Diagnostico guardado en:\n{zip_path}\n\n{resumen}", title="Diagnostico"
            )

    def play_file(self, musicxml_path: str, method: str = "homr"):
        """
        Abre el reproductor visual (WebView) para un .musicxml de la lista.
        Las paginas se buscan en PLAYER_ASSETS/<nombre>/pN.png
        """
        try:
            prepare_and_play(
                musicxml_path=musicxml_path,
                work_dir=PLAYER_WORK,
                assets_dir=PLAYER_ASSETS,
                method=method,
                on_error=lambda msg: self.show_info(
                    text=f"Reproductor: {msg[:400]}", title="Error"
                ),
            )
        except Exception as e:
            eprint(f"Error abriendo el reproductor: {e}")
            self.show_info(text=f"No se pudo abrir el reproductor: {e}", title="Error")

    def open_menu(self, button):
        self.menu.caller = button
        self.menu.open()

    def menu_callback(self):
        self.menu.dismiss()

    def _omr_service(self, encender: bool, texto: str = "Transcribiendo partitura..."):
        """
        Enciende/apaga el servicio en primer plano que sostiene el proceso
        durante la transcripcion (ver java/OmrForegroundService.java).

        El servicio se declara en el manifiesto desde p4a_hook.py, porque
        ninguna opcion de buildozer permite agregar un <service> con
        foregroundServiceType al <application> sin mandarlo a otro proceso.

        Sin el, al irse a otra app Android congela el proceso y el OMR queda a
        medias: con PDFs largos eso obligaba a quedarse mirando la pantalla.
        Nunca debe romper el escaneo, asi que cualquier fallo se registra y se
        sigue: si el servicio no arranca, se pierde el trabajo en segundo plano
        pero la transcripcion en primer plano funciona igual que siempre.
        """
        if platform != "android":
            return
        try:
            BuildVersion = autoclass("android.os.Build$VERSION")
            contexto = activity.getApplicationContext()
            # setClassName(Context, String) en vez de Intent(Context, Class):
            # autoclass() devuelve un wrapper de pyjnius, no un java.lang.Class,
            # asi que el constructor con Class no resuelve de forma confiable.
            intent = Intent()
            intent.setClassName(contexto, "com.musicomr.app.OmrForegroundService")
            if encender:
                intent.putExtra("text", texto)
                # Desde Android 8 un servicio en primer plano no se puede
                # arrancar con startService() estando en background.
                if BuildVersion.SDK_INT >= 26:  # noqa: PLR2004
                    activity.startForegroundService(intent)
                else:
                    activity.startService(intent)
            else:
                activity.stopService(intent)
        except Exception as e:
            eprint(f"No se pudo {'iniciar' if encender else 'detener'} el servicio OMR: {e}")

    # Homr methods
    def start_inference(self, path_to_images: list, out_paths: list = [], verify: bool = False):
        # go to progress page
        self.change_screen("progress")
        self._omr_service(True)
        executor = ThreadPoolExecutor(max_workers=1)
        self.homr_future = executor.submit(self.run_homr, path_to_images, out_paths, verify)
        # Se apaga con un callback del future y no con un try/finally dentro de
        # run_homr porque ese metodo tiene varias salidas; asi queda cubierto
        # tambien el caso de que termine por una excepcion. Se rebota al hilo de
        # UI via Clock porque stopService() toca la actividad de Android.
        self.homr_future.add_done_callback(
            lambda f: Clock.schedule_once(lambda dt: self._omr_service(False), 0)
        )

        update = Thread(target=self.root.get_screen("progress").update_progress_bar, daemon=True)
        update.start()

    def run_homr(self, paths: list, out_paths: list, verify: bool):
        t0 = perf_counter()
        # Limpiamos restos de corridas anteriores: mas abajo, si no encontramos el
        # archivo por nombre exacto, tomamos "el mas reciente", y un sobrante viejo
        # daria coordenadas equivocadas.
        try:
            import glob as _glob
            for _stale in _glob.glob(os.path.join(XML_PATH, "*.page.png")) + _glob.glob(
                os.path.join(XML_PATH, "*.coords.json")
            ):
                os.remove(_stale)
        except Exception:
            pass
        out_paths_final = []
        page_assets = []  # (png, coords) de cada pagina, EN ORDEN, para el reproductor
        total_pages = len([p for p in paths if p is not None])
        for page_num, (path, out_path) in enumerate(
            zip_longest(paths, out_paths), start=1
        ):
            # Para que la pantalla de progreso muestre "Página X/N"
            self.page_info = (page_num, total_pages)
            if out_path is None:
                out_path = os.path.join(
                    XML_PATH,
                    f"transcribed-music-{datetime.now().strftime('%Y-%m-%d-%H-%M-%S')}.musicxml",
                )

            if platform == "android":
                try:
                    homr(path=path, output_path=out_path)
                except Exception as e:
                    eprint(e)
                    text = f"An error occured during inference: {e}"
                    return True, text
            else:
                homr(path=path, output_path=out_path)

            # --- Guardar imagen y coordenadas para el reproductor visual ---
            # Se guardan como temporales y al final se renombran a
            # <xml final>.pN.png / .pN.coords.json (soporta PDFs multipagina).
            base = os.path.splitext(out_path)[0]
            png_tmp = base + ".__page.tmp"
            coords_tmp = base + ".__coords.tmp"

            # IMPORTANTE: se usa la .page.png que exporta homr (parcheado) y NO la
            # imagen original subida, porque homr aplica autocrop() + resize_image()
            # antes de detectar: los rectangulos de compas solo calzan sobre esa.
            # El nombre del xml se arma con un timestamp de segundos, asi que en
            # documentos de varias paginas el nombre exacto puede no coincidir.
            # Por eso: primero probamos el nombre exacto y, si no esta, tomamos el
            # archivo mas reciente que homr acaba de escribir.
            def _find_recent(suffix):
                exact = base + suffix
                if os.path.exists(exact):
                    return exact
                try:
                    import glob as _glob
                    cands = _glob.glob(os.path.join(XML_PATH, "*" + suffix))
                    if cands:
                        return max(cands, key=os.path.getmtime)
                except Exception:
                    pass
                return None

            saved_png = None
            homr_page = _find_recent(".page.png")
            if homr_page and os.path.exists(homr_page):
                try:
                    os.replace(homr_page, png_tmp)
                    saved_png = png_tmp
                except Exception as e:
                    eprint(f"No se pudo tomar la imagen de homr: {e}")
            if saved_png is None:
                # Respaldo: la imagen original (sin coordenadas alineadas)
                try:
                    import shutil
                    shutil.copyfile(path, png_tmp)
                    saved_png = png_tmp
                except Exception as e:
                    eprint(f"No se pudo guardar la imagen del reproductor: {e}")

            # Coordenadas: las exporta homr como <base>.coords.json
            saved_coords = None
            coords_candidates = [
                _find_recent(".coords.json"),
                "output_coordinates.json",
                os.path.join(os.getcwd(), "output_coordinates.json"),
                os.path.join(APP_PATH, "output_coordinates.json"),
                os.path.join(XML_PATH, "output_coordinates.json"),
                os.path.join(os.path.dirname(out_path), "output_coordinates.json"),
            ]
            for cand in coords_candidates:
                if cand and os.path.exists(cand):
                    try:
                        os.replace(cand, coords_tmp)
                        saved_coords = coords_tmp
                        break
                    except Exception as e:
                        eprint(f"No se pudieron guardar las coordenadas: {e}")
            if saved_coords is None:
                eprint("AVISO: no se encontraron coordenadas de compases; el "
                       "reproductor mostrara la partitura sin compases clicables.")

            page_assets.append((saved_png, saved_coords))
            # ----------------------------------------------------------------

            if not verify:
                os.remove(path)  # remove images
            out_paths_final.append(out_path)  # used for merging xmls

        time = perf_counter() - t0

        if verify:
            try:
                validation_metrics, n_errors = rate_folder(
                    "test_data/entertainer", compare_all=True
                )

                ser = validation_metrics.total_ser * 100

                if ser < 3:
                    text = f"Results are great. The average difference was {ser} with a total of {n_errors} failures. It took {round(time, 2)}s"
                else:
                    text = f"Results are bad. The average difference was {ser} with a total of {n_errors} failures. Please report this on Github: github.com/liebharc/homr (this is the underlying OMR engine, not this app's own code). It took {round(time, 2)}s"
                return True, text

            except Exception as e:
                text = f"An error occured during validation: {e}"
                return True, text
        else:
            # Merge xmls
            if len(out_paths_final) >= 2:
                out_path = os.path.join(
                    XML_PATH,
                    f"merged-music-{datetime.now().strftime('%Y-%m-%d-%H-%M-%S')}.musicxml",
                )

                merge_xmls(out_paths_final, out_path)

                for file in out_paths_final:
                    os.remove(file)

                out_paths_final = [out_path]

            # rename xml to user given name
            music_title = safe_filename(str(self.root.get_screen("progress").ids.title.text))
            if music_title:
                new_path = os.path.join(XML_PATH, f"{music_title}.musicxml")
                if not os.path.exists(new_path):
                    os.rename(out_paths_final[0], new_path)
                    out_paths_final = [new_path]

            # --- Dejar las imagenes/coordenadas del reproductor en su carpeta
            # propia (PLAYER_ASSETS/<nombre>/pN.png), NO junto al .musicxml:
            # la pantalla Home lista el contenido de XML_PATH y cualquier archivo
            # extra ahi aparece como un documento separado.
            final_xml = out_paths_final[0]
            stem = os.path.splitext(os.path.basename(final_xml))[0]
            dest_dir = os.path.join(PLAYER_ASSETS, stem)
            try:
                os.makedirs(dest_dir, exist_ok=True)
            except Exception as e:
                eprint(f"No se pudo crear la carpeta del reproductor: {e}")

            for i, (png_tmp, coords_tmp) in enumerate(page_assets, start=1):
                if png_tmp and os.path.exists(png_tmp):
                    try:
                        os.replace(png_tmp, os.path.join(dest_dir, f"p{i}.png"))
                    except Exception as e:
                        eprint(f"No se pudo mover la imagen de la pagina {i}: {e}")
                if coords_tmp and os.path.exists(coords_tmp):
                    try:
                        os.replace(coords_tmp, os.path.join(dest_dir, f"p{i}.coords.json"))
                    except Exception as e:
                        eprint(f"No se pudieron mover las coords de la pagina {i}: {e}")
            # ----------------------------------------------------------------

            # and go back
            Clock.schedule_once(lambda dt: self.change_screen("landing"))

        return False, ""

    def start_download(self, scanner: bool = False, file_chooser: bool = False):
        self.dialog_download.dismiss()
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.future = self.executor.submit(download_weights)
        update = Thread(
            target=self.root.get_screen("downloadpage").update_download_bar,
            args=(
                scanner,
                file_chooser,
            ),
            daemon=True,
        )
        update.start()
        Clock.schedule_once(lambda dt: self.change_screen("downloadpage"), 0.1)

    def check_download_assets(
        self, scanner: bool = False, file_chooser: bool = False, validation: bool = False
    ):
        """
        If not all models are downloaded it will create a Dialog informing the user
        that the App wants to download the models. If the user allows it, the app will switch
        to the downloadpage (which displays a progress bar).
        If all models are downloaded it will directly switch the scanner/file_chooser.
        """
        self.root.get_screen("landing").ids.gen_xml.close_stack()
        self.root.get_screen("edit_file").ids.gen_xml.close_stack()
        if check_for_missing_models():
            self.dialog_download = MDDialog(
                text="You need to download assets before converting an image to .musicxml. You can also download later in the settings tab.",
                buttons=[
                    MDFlatButton(
                        id="cancel",
                        text="CANCEL",
                        on_release=lambda dt: self.dialog_download.dismiss(),
                    ),
                    MDFlatButton(
                        text="DOWNLOAD NOW",
                        on_release=lambda dt: self.start_download(scanner, file_chooser),
                    ),
                ],
            )
            self.dialog_download.open()
            return True
        elif scanner:
            if platform == "android":
                start_document_scan()
            else:
                self.pick_file()
        elif file_chooser:
            self.pick_file()
        elif not validation:
            self.show_toast("You already downloaded all assets")
        return False

    def pick_file(self):
        if platform == "android":
            intent = Intent(Intent.ACTION_GET_CONTENT)
            intent.setType("*/*")
            intent.putExtra(Intent.EXTRA_MIME_TYPES, ["image/*", "application/pdf"])
            intent.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, True)
            intent.addCategory(Intent.CATEGORY_OPENABLE)
            PythonActivity.mActivity.startActivityForResult(intent, 42)

        else:
            file_paths = filechooser.open_file(title="Select your document", multiple=True)
            self.suggested_title = (
                safe_filename(Path(file_paths[0]).stem) if file_paths else ""
            )
            Clock.schedule_once(lambda dt: self.change_screen("edit_file"))
            Clock.schedule_once(
                lambda dt: self.root.get_screen("edit_file")._display_imgs(file_paths), 0
            )

    def activity_result(self, request_code, result_code, data):
        if request_code == 42 and result_code == -1 and data:
            self.pick_file_result(data)
        elif request_code == 43 and result_code == -1 and data:
            file_paths = document_scan_result(data)
            # Documento escaneado: no hay archivo de origen, se deja el titulo vacio.
            self.suggested_title = ""
            Clock.schedule_once(lambda dt: self.change_screen("edit_file"))
            Clock.schedule_once(
                lambda dt: self.root.get_screen("edit_file")._display_imgs(file_paths), 0
            )
        else:
            eprint(
                f"An error occured in activity result: {request_code} {result_code} {bool(data)}"
            )

    def pick_file_result(self, data):
        """
        Copia y convierte lo que se eligio en el selector de archivos.

        El trabajo pesado (copiar del proveedor de documentos y, sobre todo,
        rasterizar el PDF) va en un hilo aparte: hecho en el hilo de UI, un PDF
        de 100 hojas deja la app congelada, sin dibujar ni responder, hasta que
        termina. Las URIs se leen aca, en el hilo de UI, porque pertenecen al
        Intent del resultado; a partir de ahi ya no se toca nada de la UI hasta
        volver por Clock.
        """
        uris = []
        clip = data.getClipData()
        if clip is not None:
            for i in range(clip.getItemCount()):
                uris.append(clip.getItemAt(i).getUri())
        else:
            uris.append(data.getData())

        self.show_toast("Cargando documento...")
        Thread(target=self._convertir_seleccion, args=(uris,), daemon=True).start()

    def _convertir_seleccion(self, uris):
        """Corre FUERA del hilo de UI (ver pick_file_result)."""
        storage = SharedStorage()
        file_paths = []
        original_names = []

        def add_picked_path(path):
            # Guardamos el nombre ORIGINAL antes de convertir: si es un PDF, las
            # imagenes generadas se llaman converted-pdf-<timestamp> y se perderia.
            original_names.append(Path(path).stem)
            if Path(path).suffix.lower() == ".pdf":
                timestamp = datetime.now().strftime("%Y-%m-%d-%H-%M-%S-%f")

                def avisar(hechas, total):
                    # Solo de a saltos, para no inundar el hilo de UI con toasts.
                    if total > 1 and (hechas == 1 or hechas % 10 == 0 or hechas == total):
                        Clock.schedule_once(
                            lambda dt: self.show_toast(f"Convirtiendo pagina {hechas} de {total}"),
                            0,
                        )

                file_paths.extend(
                    pdf_to_img(path, f"converted-pdf-{timestamp}", on_progress=avisar)
                )
            else:
                file_paths.append(path)

        try:
            for uri in uris:
                if uri is None:
                    continue
                path = storage._copy_uri_to_cache(uri)
                if path:
                    add_picked_path(path)
        except Exception as e:
            eprint(f"Error preparando los archivos elegidos: {e}")
            Clock.schedule_once(
                lambda dt: self.show_info(
                    text=f"No se pudo abrir el documento: {e}", title="Error"
                ),
                0,
            )
            return

        eprint(f"Picked files: {file_paths}")
        if not file_paths:
            Clock.schedule_once(lambda dt: self.show_toast("No se pudo leer el documento"), 0)
            return

        # El titulo por defecto es el nombre del archivo cargado.
        self.suggested_title = safe_filename(original_names[0]) if original_names else ""
        Clock.schedule_once(lambda dt: self.change_screen("edit_file"))
        Clock.schedule_once(
            lambda dt: self.root.get_screen("edit_file")._display_imgs(file_paths), 0
        )


if __name__ == "__main__":
    MUSICOmr().run()
