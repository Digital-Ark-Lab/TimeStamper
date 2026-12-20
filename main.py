# -*- coding: utf-8 -*-
import sys
import os
import glob
import shutil  # 导入用于高保真文件复制的库
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout,
                             QHBoxLayout, QPushButton, QFileDialog, QLabel,
                             QProgressBar, QListWidget, QColorDialog, QComboBox, 
                             QMessageBox, QDialog, QCheckBox, QLineEdit, QSplitter)
from PySide6.QtGui import QIcon, QColor, QPixmap, QImage
from PIL import Image, ImageDraw, ImageFont, ExifTags
import piexif  # 导入专门处理 EXIF 的库


def resource_path(relative_path):
    if hasattr(sys, '_MEIPASS'):
        return os.path.join(sys._MEIPASS, relative_path)
    return os.path.join(os.path.abspath("."), relative_path)


class DragDropListWidget(QListWidget):
    filesDropped = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setDragEnabled(False)
        self.setSelectionMode(QListWidget.ExtendedSelection)

        self.label = QLabel("把文件夹或照片拖拽到这里", self)
        self.label.setAlignment(Qt.AlignCenter)
        self.label.setStyleSheet("color: #999; border: 2px dashed #ccc; font-size: 24px; font-weight: bold; background-color: transparent;")
        self.label.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.label.raise_()
        self.setStyleSheet("QListWidget { border: 2px dashed #ccc; }")

    def resizeEvent(self, event):
        self.label.setGeometry(0, 0, self.width(), self.height())
        super().resizeEvent(event)
        if self.count() == 0:
            self.label.show()
        else:
            self.label.hide()

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            self.setStyleSheet("QListWidget { border: 2px solid #4CAF50; background-color: #f0f8f0; }")
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event):
        self.setStyleSheet("QListWidget { border: 2px dashed #ccc; }")
        event.accept()

    def dropEvent(self, event):
        self.setStyleSheet("QListWidget { border: 2px dashed #ccc; }")
        files = []
        for url in event.mimeData().urls():
            path = url.toLocalFile()
            if os.path.isdir(path):
                exts = ['*.jpg', '*.jpeg', '*.png', '*.JPG', '*.JPEG', '*.PNG']
                for ext in exts:
                    files.extend(glob.glob(os.path.join(path, ext)))
            elif path.lower().endswith(('.jpg', '.jpeg', '.png')):
                files.append(path)
        files = list(dict.fromkeys(files))
        if files:
            self.label.hide()
            self.filesDropped.emit(files)
            event.acceptProposedAction()
        else:
            event.ignore()

    def addItem(self, text):
        super().addItem(text)
        if self.count() > 0:
            self.label.hide()

    def addItems(self, labels):
        super().addItems(labels)
        if self.count() > 0:
            self.label.hide()

    def clear(self):
        super().clear()
        self.label.show()


class ProcessorThread(QThread):
    progress = Signal(int)
    # 线程完成信号：传递 (成功提示文字, 总数量, 正常添加数量, 跳过复制数量)
    finished_with_details = Signal(str, int, int, int)

    def __init__(self, files, font_color, font_path, style_index, enable_custom_text, photo_texts):
        super().__init__()
        self.files = files
        self.font_color = font_color
        self.font_path = font_path
        self.style_index = style_index
        self.enable_custom_text = enable_custom_text
        self.photo_texts = photo_texts  # 接收独立的照片文字映射字典
        self.completed_count = 0
        
        # 精确计数器
        self.processed_with_timestamp = 0  # 成功添加时间戳的数量
        self.copied_without_timestamp = 0   # EXIF不完整或时间乱码原样复制的数量

    @staticmethod
    def get_chinese_font(sub_font_size):
        """智能寻找系统内置中文字体层级降级机制"""
        font_paths = [
            "C:\\Windows\\Fonts\\msyh.ttc",  # 微软雅黑
            "C:\\Windows\\Fonts\\msyh.ttf",
            "C:\\Windows\\Fonts\\simhei.ttf", # 黑体
            "C:\\Windows\\Fonts\\simsun.ttc", # 宋体
        ]
        for path in font_paths:
            if os.path.exists(path):
                try:
                    return ImageFont.truetype(path, sub_font_size)
                except:
                    continue
        return ImageFont.load_default()

    def process_image(self, file_path):
        try:
            base_dir = os.path.dirname(file_path)
            output_dir = os.path.join(base_dir, "时间戳已完成")
            if not os.path.exists(output_dir):
                os.makedirs(output_dir, exist_ok=True)

            output_path = os.path.join(output_dir, os.path.basename(file_path))

            # 1. 【升级：终极绝对防御防火墙】严格检查 EXIF 数据的完整性与可解析性
            is_exif_complete = False
            raw_exif = None
            dt_obj = None  # 提前留存解析好的时间对象
            try:
                img_check = Image.open(file_path)
                if hasattr(img_check, '_getexif'):
                    raw_exif = img_check._getexif()
                
                if raw_exif:
                    # 检索关键元数据参数
                    photo_date_tag = next((k for k, v in ExifTags.TAGS.items() if v == 'DateTimeOriginal'), None)
                    make_tag = next((k for k, v in ExifTags.TAGS.items() if v == 'Make'), None)
                    model_tag = next((k for k, v in ExifTags.TAGS.items() if v == 'Model'), None)
                    
                    has_date = photo_date_tag in raw_exif and str(raw_exif[photo_date_tag]).strip()
                    has_device = (make_tag in raw_exif and str(raw_exif[make_tag]).strip()) or \
                                 (model_tag in raw_exif and str(raw_exif[model_tag]).strip())
                    
                    if has_date and has_device:
                        # 🌟 核心防御：在防火墙内部就地试解析时间，杜绝一切伪造乱码图钻空子
                        try:
                            date_str_raw = str(raw_exif[photo_date_tag]).strip()
                            date_str_clean = date_str_raw[:19]
                            dt_obj = datetime.strptime(date_str_clean, '%Y:%m:%d %H:%M:%S')
                            is_exif_complete = True  # 只有真正能被正常解析的，才给予放行
                        except Exception as parse_err:
                            print(f"防火墙就地时间解析失败 [{os.path.basename(file_path)}]: {parse_err}，将降级复制。")
                            is_exif_complete = False
            except Exception as e:
                print(f"数据完整性前置检查失败 [{file_path}]: {e}")
                is_exif_complete = False

            # 2. 防火墙拦截：任何没有设备、没有日期或日期无法解析的图片，一律不添加时间戳，高保真原样物理复制
            if not is_exif_complete or dt_obj is None:
                shutil.copy2(file_path, output_path)
                self.copied_without_timestamp += 1
                return output_dir

            # 3. 针对安全放行的纯正照片进行正常绘制与生成
            img = Image.open(file_path)

            # 提取并加载原始 EXIF 字节码，准备用于 1:1 复制
            exif_bytes = b''
            if 'exif' in img.info:
                try:
                    exif_dict = piexif.load(img.info['exif'])
                    # 重置方向标签为 1，防止二次旋转
                    if "0th" in exif_dict and piexif.ImageIFD.Orientation in exif_dict["0th"]:
                        exif_dict["0th"][piexif.ImageIFD.Orientation] = 1
                    exif_bytes = piexif.dump(exif_dict)
                except Exception as e:
                    print(f"解析/重置 EXIF 失败: {e}")
                    exif_bytes = img.info['exif']

            # 旋转校正逻辑
            try:
                if raw_exif:
                    orientation_key = next((k for k, v in ExifTags.TAGS.items() if v == 'Orientation'), None)
                    if orientation_key and orientation_key in raw_exif:
                        val = raw_exif[orientation_key]
                        if val == 3:
                            img = img.rotate(180, expand=True)
                        elif val == 6:
                            img = img.rotate(270, expand=True)
                        elif val == 8:
                            img = img.rotate(90, expand=True)
            except Exception as e:
                print(f"旋转校正异常: {e}")

            formats = ["%Y.%m.%d", "'%y %m %d", "%Y/%m/%d", "%Y-%m-%d"]
            date_str = dt_obj.strftime(formats[self.style_index])

            draw = ImageDraw.Draw(img)
            w, h = img.size
            
            # 动态计算基础字体大小与间距
            base_font_size = int(min(w, h) * 0.05)
            sub_font_size = int(base_font_size * 0.8)

            current_custom_text = self.photo_texts.get(file_path, "").strip()

            # 【全局字体对齐优化】只要开启了副标题功能，主时间戳一律换用中文字体底座
            if self.enable_custom_text:
                font_main = self.get_chinese_font(base_font_size)
                font_sub = self.get_chinese_font(sub_font_size) if current_custom_text else None
            else:
                try:
                    font_main = ImageFont.truetype(self.font_path, base_font_size)
                except:
                    font_main = ImageFont.load_default()
                font_sub = None

            margin_right = int(w * 0.05)
            if w > h:
                margin_bottom = int(h * 0.07)
            else:
                margin_bottom = int(h * 0.05)

            text_bbox_main = draw.textbbox((0, 0), date_str, font=font_main)
            text_w_main = text_bbox_main[2] - text_bbox_main[0]
            text_h_main = text_bbox_main[3] - text_bbox_main[1]

            shadow_offset = 2

            if self.enable_custom_text and current_custom_text and font_sub:
                text_bbox_sub = draw.textbbox((0, 0), current_custom_text, font=font_sub)
                text_w_sub = text_bbox_sub[2] - text_bbox_sub[0]
                text_h_sub = text_bbox_sub[3] - text_bbox_sub[1]
                
                # 行间距系数留出舒适视觉呼吸感
                line_spacing = int(sub_font_size * 0.5)

                pos_x_main = w - text_w_main - margin_right
                pos_x_sub = w - text_w_sub - margin_right
                pos_y_sub = h - text_h_sub - margin_bottom
                pos_y_main = pos_y_sub - text_h_main - line_spacing

                draw.text((pos_x_main + shadow_offset, pos_y_main + shadow_offset), date_str, fill=(0, 0, 0), font=font_main)
                draw.text((pos_x_main, pos_y_main), date_str, fill=self.font_color, font=font_main)
                draw.text((pos_x_sub + shadow_offset, pos_y_sub + shadow_offset), current_custom_text, fill=(0, 0, 0), font=font_sub)
                draw.text((pos_x_sub, pos_y_sub), current_custom_text, fill=self.font_color, font=font_sub)
            else:
                pos_x = w - text_w_main - margin_right
                pos_y = h - text_h_main - margin_bottom
                draw.text((pos_x + shadow_offset, pos_y + shadow_offset), date_str, fill=(0, 0, 0), font=font_main)
                draw.text((pos_x, pos_y), date_str, fill=self.font_color, font=font_main)

            if exif_bytes:
                img.save(output_path, quality=95, exif=exif_bytes)
            else:
                img.save(output_path, quality=95)
                
            self.processed_with_timestamp += 1
            return output_dir
        except Exception as e:
            print(f"处理图片出错 [{file_path}]: {e}")
            return None

    def run(self):
        last_output_dir = ""
        with ThreadPoolExecutor(max_workers=4) as executor:
            futures = [executor.submit(self.process_image, f) for f in self.files]
            for future in futures:
                res = future.result()
                if res:
                    last_output_dir = res
                self.completed_count += 1
                self.progress.emit(self.completed_count)

        if last_output_dir and os.path.exists(last_output_dir):
            os.startfile(last_output_dir)
            
        total = len(self.files)
        if self.copied_without_timestamp > 0:
            msg = f"全部处理完成！总计照片: {total} 张 (其中 {self.processed_with_timestamp} 张成功添加时间戳，{self.copied_without_timestamp} 张因元数据不全或解析失败已原样复制)"
        else:
            msg = f"全部处理完成！总计照片: {total} 张已成功添加时间戳。"
            
        self.finished_with_details.emit(msg, total, self.processed_with_timestamp, self.copied_without_timestamp)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("照片时间戳工具")
        self.setMinimumSize(550, 650)
        self.resize(550, 650) 

        logo_path = resource_path("logo.png")
        if os.path.exists(logo_path):
            self.setWindowIcon(QIcon(logo_path))

        self.selected_files = []
        self.text_color = (255, 120, 0)
        self.font_name = "DotGothic16-Regular.ttf"
        self._threads = []
        
        self.photo_texts = {} 
        self._is_updating_input = False 

        self.main_splitter = QSplitter(Qt.Horizontal)
        self.central_widget = self.main_splitter
        self.setCentralWidget(self.main_splitter)

        # ================== 左侧控制面板 ==================
        left_widget = QWidget()
        left_layout = QVBoxLayout(left_widget)
        left_layout.setContentsMargins(10, 10, 10, 10)

        top_settings_layout = QHBoxLayout()
        top_settings_layout.addWidget(QLabel("选择时间戳格式:"))
        self.style_combo = QComboBox()
        self.style_combo.addItems(["2026.04.13", "'26 04 13", "2026/04/13", "2026-04-13"])
        self.style_combo.currentIndexChanged.connect(self.update_preview)
        top_settings_layout.addWidget(self.style_combo)

        top_settings_layout.addSpacing(15) 

        self.chk_custom_text = QCheckBox("启用副标题自定义文字")
        self.chk_custom_text.stateChanged.connect(self.toggle_custom_panel)
        top_settings_layout.addWidget(self.chk_custom_text)
        
        top_settings_layout.addStretch(1)
        left_layout.addLayout(top_settings_layout)

        self.list_widget = DragDropListWidget()
        self.list_widget.filesDropped.connect(self.handle_files)
        self.list_widget.itemSelectionChanged.connect(self.on_item_selection_changed) 
        left_layout.addWidget(self.list_widget)

        btn_box = QVBoxLayout()
        selection_row = QHBoxLayout()

        self.btn_select = QPushButton("选择部分照片")
        self.btn_select.setFixedHeight(40)
        self.btn_select.clicked.connect(self.select_files)

        self.btn_select_dir = QPushButton("选择整个文件夹")
        self.btn_select_dir.setFixedHeight(40)
        self.btn_select_dir.clicked.connect(self.select_directory)

        selection_row.addWidget(self.btn_select)
        selection_row.addWidget(self.btn_select_dir)
        btn_box.addLayout(selection_row)

        self.btn_color = QPushButton("修改文字颜色 (建议默认颜色即可)")
        self.btn_color.setFixedHeight(35)
        self.btn_color.clicked.connect(self.choose_color)
        btn_box.addWidget(self.btn_color)
        left_layout.addLayout(btn_box)

        self.progress_bar = QProgressBar()
        self.progress_bar.setAlignment(Qt.AlignCenter)
        self.progress_bar.setStyleSheet("""
            QProgressBar { border: 1px solid grey; border-radius: 5px; text-align: center; height: 25px; font-weight: bold; }
            QProgressBar::chunk { background-color: #4CAF50; }
        """)
        left_layout.addWidget(self.progress_bar)

        self.btn_start = QPushButton("开始处理照片")
        self.btn_start.setFixedHeight(50)
        self.btn_start.setStyleSheet("background-color: #2E7D32; color: white; font-weight: bold; font-size: 14px;")
        self.btn_start.clicked.connect(self.start_process)
        left_layout.addWidget(self.btn_start)

        self.btn_info = QPushButton("软件介绍与开发背景")
        self.btn_info.setFixedHeight(35)
        self.btn_info.setStyleSheet("background-color: #f0f0f0; border: 1px dashed #999; color: #555;")
        self.btn_info.clicked.connect(self.show_tutorial)
        left_layout.addWidget(self.btn_info)

        self.main_splitter.addWidget(left_widget)

        # ================== 右侧实时预览与多功能控制面板 ==================
        self.right_panel = QWidget()
        right_layout = QVBoxLayout(self.right_panel)
        right_layout.setContentsMargins(10, 10, 10, 10)
        
        right_layout.addWidget(QLabel("<b>效果实时预览窗口</b> "))
        
        self.lbl_preview = QLabel()
        self.lbl_preview.setAlignment(Qt.AlignCenter) 
        self.lbl_preview.setStyleSheet("""
            QLabel { 
                background-color: #F0F0F0; 
                border: 2px solid #e0e0e0; 
                border-radius: 4px;
                padding: 20px;
            }
        """)
        right_layout.addWidget(self.lbl_preview, stretch=1)

        sync_control_box = QVBoxLayout()
        sync_control_box.setSpacing(4)
        
        sync_control_box.addWidget(QLabel("选中照片输入文字："))
        self.txt_custom_input = QLineEdit()
        self.txt_custom_input.setPlaceholderText("比如广东-韶关-丹霞山")
        self.txt_custom_input.textChanged.connect(self.on_input_text_changed)
        sync_control_box.addWidget(self.txt_custom_input)

        self.lbl_hint_text = QLabel("💡 **提示：中文字体已自动适配为微软雅黑，取消勾选即可还原复古像素字体")
        self.lbl_hint_text.setWordWrap(True)
        self.lbl_hint_text.setStyleSheet("color: #777777; font-size: 12px; padding: 2px 0px; ")
        sync_control_box.addWidget(self.lbl_hint_text)

        sync_btn_row = QHBoxLayout()
        self.btn_sync_selected = QPushButton("同步到左侧已选中的多张照片")
        self.btn_sync_selected.setToolTip("按住 Ctrl 或 Shift 可以在左侧点选多张照片，点击此键可将当前文字一键批量同步给它们。")
        self.btn_sync_selected.clicked.connect(self.sync_to_selected_items)
        
        self.btn_sync_all = QPushButton("一键同步到全列表所有照片")
        self.btn_sync_all.clicked.connect(self.sync_to_all_items)
        
        sync_btn_row.addWidget(self.btn_sync_selected)
        sync_btn_row.addWidget(self.btn_sync_all)
        sync_control_box.addLayout(sync_btn_row)
        
        right_layout.addLayout(sync_control_box)

        self.main_splitter.addWidget(self.right_panel)
        
        self.right_panel.hide()
        self.main_splitter.setSizes([550, 0])

    def toggle_custom_panel(self, state):
        is_checked = (state == Qt.Checked.value)
        if is_checked:
            self.right_panel.show()
            self.setMinimumWidth(950)
            self.resize(950, self.height())
            self.main_splitter.setSizes([500, 450])
            self.on_item_selection_changed()
        else:
            self.right_panel.hide()
            self.setMinimumWidth(550)
            self.resize(550, self.height())
            self.main_splitter.setSizes([550, 0])
            self.update_preview()

    def on_item_selection_changed(self):
        if self._is_updating_input:
            return
            
        current_item = self.list_widget.currentItem()
        if not current_item:
            self.lbl_preview.setPixmap(QPixmap())
            self.lbl_preview.setText("点击照片预览效果")
            self.txt_custom_input.clear()
            return

        file_path = current_item.text()
        
        self._is_updating_input = True
        saved_text = self.photo_texts.get(file_path, "")
        self.txt_custom_input.setText(saved_text)
        self._is_updating_input = False

        self.update_preview()

    def on_input_text_changed(self, text):
        if self._is_updating_input:
            return
            
        current_item = self.list_widget.currentItem()
        if not current_item:
            return

        file_path = current_item.text()
        self.photo_texts[file_path] = text 
        self.update_preview()

    def sync_to_selected_items(self):
        current_text = self.txt_custom_input.text()
        selected_items = self.list_widget.selectedItems()
        if not selected_items:
            QMessageBox.information(self, "提示", "请在左侧照片列表中，按住 Ctrl 键点选多张需要同步的目标照片。")
            return
            
        for item in selected_items:
            self.photo_texts[item.text()] = current_text
        QMessageBox.information(self, "同步成功", f"已成功将当前文本同步给选中的 {len(selected_items)} 张照片！")
        self.update_preview()

    def sync_to_all_items(self):
        current_text = self.txt_custom_input.text()
        if self.list_widget.count() == 0:
            return
            
        for i in range(self.list_widget.count()):
            file_path = self.list_widget.item(i).text()
            self.photo_texts[file_path] = current_text
        QMessageBox.information(self, "同步成功", f"一键复制完毕！已同步至列表中全部 {self.list_widget.count()} 张照片！")
        self.update_preview()

    def update_preview(self):
        """预览渲染：同样完美继承防火墙闭环策略，确保虚假无时间戳图在右侧准确显示无法添加提示"""
        if not self.list_widget.currentItem():
            self.lbl_preview.setText("点击照片预览效果")
            return

        current_item = self.list_widget.currentItem()
        file_path = current_item.text()
        if not os.path.exists(file_path):
            return

        try:
            img_raw = Image.open(file_path)
            
            # 校正旋转
            raw_exif = img_raw._getexif() if hasattr(img_raw, '_getexif') else None
            if raw_exif:
                try:
                    orientation_key = next((k for k, v in ExifTags.TAGS.items() if v == 'Orientation'), None)
                    if orientation_key and orientation_key in raw_exif:
                        val = raw_exif[orientation_key]
                        if val == 3: img_raw = img_raw.rotate(180, expand=True)
                        elif val == 6: img_raw = img_raw.rotate(270, expand=True)
                        elif val == 8: img_raw = img_raw.rotate(90, expand=True)
                except:
                    pass

            # 🌟 核心同步修改：预览层同步引入【绝对防御防火墙】判定逻辑
            is_preview_exif_complete = False
            dt_obj = None
            if raw_exif:
                photo_date_tag = next((k for k, v in ExifTags.TAGS.items() if v == 'DateTimeOriginal'), None)
                make_tag = next((k for k, v in ExifTags.TAGS.items() if v == 'Make'), None)
                model_tag = next((k for k, v in ExifTags.TAGS.items() if v == 'Model'), None)
                
                has_date = photo_date_tag in raw_exif and str(raw_exif[photo_date_tag]).strip()
                has_device = (make_tag in raw_exif and str(raw_exif[make_tag]).strip()) or \
                             (model_tag in raw_exif and str(raw_exif[model_tag]).strip())
                
                if has_date and has_device:
                    try:
                        date_str_raw = str(raw_exif[photo_date_tag]).strip()
                        date_str_clean = date_str_raw[:19]
                        dt_obj = datetime.strptime(date_str_clean, '%Y:%m:%d %H:%M:%S')
                        is_preview_exif_complete = True
                    except:
                        is_preview_exif_complete = False

            # 如果没有通过防火墙，预览区域直接给出文案反馈，告知用户此图实际运行中会被原样复制跳过
            if not is_preview_exif_complete or dt_obj is None:
                self.lbl_preview.setPixmap(QPixmap())
                self.lbl_preview.setText(f"⚠️ 提示：\n[{os.path.basename(file_path)}]\n因 EXIF 摄影数据不完整或损坏，\n系统判定为【非原图】。\n开始处理后，此照片将【原样高保真复制】，\n不印制任何时间戳。")
                return

            # 缩放大图用于快速预览渲染
            img_raw.thumbnail((800, 600))
            img = img_raw.convert("RGB")

            formats = ["%Y.%m.%d", "'%y %m %d", "%Y/%m/%d", "%Y-%m-%d"]
            date_str = dt_obj.strftime(formats[self.style_combo.currentIndex()])

            draw = ImageDraw.Draw(img)
            w, h = img.size
            
            base_font_size = int(min(w, h) * 0.05)
            sub_font_size = int(base_font_size * 0.8)

            custom_text = self.photo_texts.get(file_path, "").strip()

            if self.chk_custom_text.isChecked():
                font_main = ProcessorThread.get_chinese_font(base_font_size)
                font_sub = ProcessorThread.get_chinese_font(sub_font_size) if custom_text else None
            else:
                try:
                    font_main = ImageFont.truetype(resource_path(self.font_name), base_font_size)
                except:
                    font_main = ImageFont.load_default()
                font_sub = None

            margin_right = int(w * 0.05)
            if w > h: margin_bottom = int(h * 0.07)
            else: margin_bottom = int(h * 0.05)

            text_bbox_main = draw.textbbox((0, 0), date_str, font=font_main)
            text_w_main = text_bbox_main[2] - text_bbox_main[0]
            text_h_main = text_bbox_main[3] - text_bbox_main[1]

            shadow_offset = 2

            if self.chk_custom_text.isChecked() and custom_text and font_sub:
                text_bbox_sub = draw.textbbox((0, 0), custom_text, font=font_sub)
                text_w_sub = text_bbox_sub[2] - text_bbox_sub[0]
                text_h_sub = text_bbox_sub[3] - text_bbox_sub[1]
                
                line_spacing = int(sub_font_size * 0.5)

                pos_x_main = w - text_w_main - margin_right
                pos_x_sub = w - text_w_sub - margin_right
                pos_y_sub = h - text_h_sub - margin_bottom
                pos_y_main = pos_y_sub - text_h_main - line_spacing

                draw.text((pos_x_main + shadow_offset, pos_y_main + shadow_offset), date_str, fill=(0, 0, 0), font=font_main)
                draw.text((pos_x_main, pos_y_main), date_str, fill=self.text_color, font=font_main)
                draw.text((pos_x_sub + shadow_offset, pos_y_sub + shadow_offset), custom_text, fill=(0, 0, 0), font=font_sub)
                draw.text((pos_x_sub, pos_y_sub), custom_text, fill=self.text_color, font=font_sub)
            else:
                pos_x = w - text_w_main - margin_right
                pos_y = h - text_h_main - margin_bottom
                draw.text((pos_x + shadow_offset, pos_y + shadow_offset), date_str, fill=(0, 0, 0), font=font_main)
                draw.text((pos_x, pos_y), date_str, fill=self.text_color, font=font_main)

            from io import BytesIO
            img_buffer = BytesIO()
            img.save(img_buffer, format="JPEG")
            
            pixmap = QPixmap()
            pixmap.loadFromData(img_buffer.getvalue(), "JPEG")
            
            avail_w = max(50, self.lbl_preview.width() - 40)
            avail_h = max(50, self.lbl_preview.height() - 40)
            target_pixmap = pixmap.scaled(avail_w, avail_h, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            
            self.lbl_preview.setPixmap(target_pixmap)
        except Exception as e:
            self.lbl_preview.setText(f"渲染预览图发生异常: {e}")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.list_widget.currentItem():
            self.update_preview()

    def handle_files(self, files):
        if files:
            self.selected_files = files
            self.list_widget.clear()
            self.list_widget.addItems(files)
            self.progress_bar.setMaximum(len(files))
            self.progress_bar.setValue(0)
            if self.list_widget.count() > 0:
                self.list_widget.setCurrentRow(0) 
                self.on_item_selection_changed()

    def select_files(self):
        files, _ = QFileDialog.getOpenFileNames(self, "选择图片", "", "Images (*.jpg *.jpeg *.png)")
        if files:
            self.handle_files(files)

    def select_directory(self):
        dir_path = QFileDialog.getExistingDirectory(self, "选择包含照片的文件夹")
        if dir_path:
            exts = ['*.jpg', '*.jpeg', '*.png', '*.JPG', '*.JPEG', '*.PNG']
            found_files = []
            for ext in exts:
                found_files.extend(glob.glob(os.path.join(dir_path, ext)))
            if found_files:
                self.handle_files(found_files)
            else:
                QMessageBox.warning(self, "提示", "该文件夹内未找到有效的照片文件。")

    def choose_color(self):
        current_color = QColor(self.text_color[0], self.text_color[1], self.text_color[2])
        color = QColorDialog.getColor(current_color, self, "选择时间戳颜色")
        if color.isValid():
            self.text_color = (color.red(), color.green(), color.blue())
            self.update_preview()

    def show_tutorial(self):
        tutorial_dialog = QDialog(self)
        tutorial_dialog.setWindowTitle("软件介绍与开发背景")
        
        screen = self.screen() if hasattr(self, 'screen') else QApplication.primaryScreen()
        dpr = screen.devicePixelRatio() if screen else 1.0
        
        logical_width = int(1000 / dpr)
        
        tutorial_dialog.setMinimumWidth(logical_width)
        tutorial_dialog.setMaximumWidth(logical_width)
        
        tutorial_dialog.setWindowFlags(Qt.Window | Qt.WindowTitleHint | Qt.WindowCloseButtonHint)
        tutorial_dialog.setStyleSheet("background-color: #ffffff; border-radius: 0px;")
        
        main_v_layout = QVBoxLayout(tutorial_dialog)
        main_v_layout.setContentsMargins(0, 0, 0, 0)
        main_v_layout.setSpacing(0)

        content_label = QLabel()
        content_label.setWordWrap(True)
        content_label.setOpenExternalLinks(True) 
        content_label.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.LinksAccessibleByMouse)
        content_label.setMaximumWidth(logical_width)
        content_label.setStyleSheet("background: white; padding: 30px; border: none; line-height: 150%;")

        content = """
<div style='font-family: "微软雅黑", "Microsoft YaHei", sans-serif; color: #333; line-height: 1.6; padding: 5px;'>
    <h2 style='color: #2E7D32; text-align: center; margin-top: 0;'>照片时间戳工具 软件介绍与开发背景</h2>
    <hr style='border: none; border-top: 1px solid #eee; margin-bottom: 20px;'>

    <section>
        <p><b>一、 开发者信息</b><br>
        制作单位：01数字化与共享中心<br>
        开发者：阿冰<br>
        联系方式：imliubing123（微信，如有建议、bug、欢迎与我沟通）<br>
        开发语言：基于 Python 构建。</p>
    </section>

    <section>
        <p><b>二、 软件介绍</b><br>
        本软件通过提取照片 EXIF 元数据用于时间戳的自动生成。<br>
        <b>核心特性：</b>支持自动旋转校正、全自动双行右对齐向左延伸、多线程高速批处理。<b>本版本全新升级实现了成品照 1:1 精准无损集成与重置原始 EXIF 摄影元数据，并提供了按需调用的副标题自定义手工文字输入与右侧照片画面效果实时渲染预览面板。</b><br>
        <span style='color: #666;'>小小遗憾：部分经过二次修图（丢失 EXIF 信息）的照片可能无法识别原始拍摄日期。</span></p>
    </section>

    <section>
        <p><b>三、 使用指南（重要避坑！）</b><br>
        为了确保照片能生成正确的时间戳，请务必保证照片元数据（EXIF） 的完整性</p>
        <p><b>不同的拍摄设备，获取原图方法：</b></p>
        <div style='background-color: #f9f9f9; padding: 15px; border-left: 4px solid #2E7D32; margin-bottom: 15px;'>
            <p style='margin: 0 0 10px 0;'><b>1、上传</b><br>直接上传到阿里或百度网盘，元数据完整保存。</p>
            <p style='margin: 0 0 10px 0;'><b>2、拷贝</b><br>● <b>苹果手机（Windows）：</b>数据线连接手机 &gt; 此电脑 &gt; Apple iPhone &gt; Internal Storage &gt; 找到对应文件夹拷贝<br>● <b>安卓手机（Windows）：</b>数据线连接电脑 &gt; 手机下拉菜单选“传输文件” &gt; 此电脑 &gt; [手机型号] &gt; 内部存储 &gt; DCIM &gt; Camera &gt; 拷贝<br>● <b>相机（Windows）：</b>取出 SD 卡 &gt; 插入读卡器 &gt; 接入电脑 &gt; 此电脑 &gt; USB 驱动器 &gt; DCIM &gt; 100XXXXX &gt; 拷贝</p>
        </div>
        <p><span style='color: #d32f2f;'>● 避坑指南：请勿使用 QQ 或微信等即时聊天工具传输照片</span></p>
    </section>

    <section>
        <p><b>四、 授权与法律说明</b><br>
        ● <b>防骗提醒：</b>本软件由阿冰个人出于爱好开发，完全免费分享。<br>
        ● <b>软件属性：</b>自由软件 (Free Software)。支持个人及商业用户免费使用、自由分发。<br>
        ● <b>字体授权：</b>内置 Google DotGothic16 (SIL OFL 协议)，可免费商用分发。</p>
    </section>

    <section>
        <p><b>五、 开发者心声</b><br>
        <b>● 背景介绍</b><br>
        阿冰是 90 后 IT 佬，也是一个社工 social worker（转行做了 4 年社工，也是物质到精神的历程，很开心）拍摄爱好者，10 多年来拍摄了几十万张照片，后兼职开了淘宝小店，做高质量照片印制，部分顾客也有为照片做后期处理的需求，很多软件不允许商用。</p>
        <p>于我自己开发，这就是「照片时间戳」和「照片水印」等这些软件的由来。</p>

        <p style='margin-top: 20px;'><b>● 高高质量兼职业务：</b></p>
        
        <div style='margin-bottom: 18px; padding: 12px 15px; background-color: #f0f4f0; border-radius: 4px; border-left: 3px solid #2E7D32;'>
            <p style='margin: 0;'><span style='background-color: #2E7D32; color: white; padding: 2px 6px; border-radius: 3px; font-size: 0.9em; margin-right: 8px;'>高质量印照片</span><br>
            <span style='display: block; margin-top: 5px;'>微喷打印，原装进口耗材，自费做了 SGS 无毒认证，色彩和分辨率都远超一般冲印技术。</span></p>
        </div>

        <div style='margin-bottom: 18px; padding: 12px 15px; background-color: #f0f4f0; border-radius: 4px; border-left: 3px solid #2E7D32;'>
            <p style='margin: 0;'><span style='background-color: #2E7D32; color: white; padding: 2px 6px; border-radius: 3px; font-size: 0.9em; margin-right: 8px;'>高质量扫描</span><br>
            <span style='display: block; margin-top: 5px;'>全系进口扫描设备、独立数字化工作室、硬硬核科普先行者（扫描行业中第一个做 DPI 科普的）。</span></p>
        </div>

        <p style='color: #2E7D32; font-style: italic; margin-left: 15px; margin-bottom: 25px;'>照片印了 20 万张，扫描了 10 多万张，口碑极佳。</p>

        <div style='border-top: 1px dashed #ccc; padding-top: 15px;'>
            <p><b>● 个人与社会责任：</b><br>
            关注环保 10 多年，现店里面的发货（打包）物料 80% 由全降解材料组成，尽可能降低环境负担。</p>
        </div>

        <p><b>● 非营利：</b><br>
        如果您觉得好用，欢迎关注我淘宝小店
        <a href='https://shop183295350.taobao.com/' style='color: #0000FF; text-decoration: underline; font-weight: bold;'>『小三洗照片』</a>
        给予支持（无需消费，点个关注即是最大的鼓励）。</p>
        
        <p style='text-align: center; margin-top: 30px; color: #888; font-size: 0.9em;'>后续，我应该还会陆续开发相关小软件共享出来，独乐乐不如众乐乐( ^ω^)</p>
    </section>
</div>"""
        content_label.setText(content)
        main_v_layout.addWidget(content_label)

        btn_container = QWidget()
        btn_container.setMaximumWidth(logical_width)
        btn_container.setStyleSheet("background: white;")
        btn_layout = QVBoxLayout(btn_container)
        btn_layout.setContentsMargins(30, 10, 30, 30)
        
        close_btn = QPushButton("确 定")
        close_btn.setFixedHeight(45)
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.setStyleSheet("background-color: #2E7D32; color: white; font-weight: bold; border: none;")
        close_btn.clicked.connect(tutorial_dialog.accept)
        btn_layout.addWidget(close_btn)
        
        main_v_layout.addWidget(btn_container)

        tutorial_dialog.adjustSize() 
        tutorial_dialog.exec()

    def start_process(self):
        if not self.selected_files:
            return
        self.btn_start.setEnabled(False)
        self.btn_select.setEnabled(False)
        self.btn_select_dir.setEnabled(False)
        f_path = resource_path(self.font_name)
        
        thread = ProcessorThread(
            self.selected_files, 
            self.text_color, 
            f_path, 
            self.style_combo.currentIndex(),
            self.chk_custom_text.isChecked(),
            self.photo_texts 
        )
        self._threads.append(thread)
        
        thread.progress.connect(self.progress_bar.setValue)
        thread.finished_with_details.connect(lambda msg, t, p, c, th=thread: self.on_done(msg, th))
        thread.start()

    def on_done(self, msg, thread):
        self.btn_start.setEnabled(True)
        self.btn_select.setEnabled(True)
        self.btn_select_dir.setEnabled(True)
        
        self.list_widget.addItem(msg)
        self.list_widget.scrollToBottom()
        
        QMessageBox.information(self, "批量处理完成", msg)
        
        if thread in self._threads:
            self._threads.remove(thread)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())