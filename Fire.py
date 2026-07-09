'''
项目名称：K230 火焰检测 + 物理自锁报警 + SD卡存图 (精简OSD显示版)
修改点：
1. 引入 FPIOA 模块，强制解锁被 JTAG 占用的 GPIO 6 引脚。
2. 彻底修复 LED1 不闪烁的问题，实现完美的双灯警车爆闪。
'''
import gc
import os
import time
import aicube
import image
import nncase_runtime as nn
import ujson
import ulab.numpy as np
from libs.PipeLine import ScopedTiming
from libs.Utils import *
from media.display import *
from media.media import *
from media.sensor import *
from machine import Pin, FPIOA # <--- 【关键修复1】：导入 FPIOA 模块

# ==========================================
# ⚡ 一、 硬件外设与报警配置
# ==========================================
LED1_PIN_NUM = 6
LED2_PIN_NUM = 42
RESET_BTN_PIN_NUM = 13
LED_ON = 0
LED_OFF = 1

# 强制将 Pin 6 和 Pin 42 映射为纯粹的通用 GPIO 功能
fpioa = FPIOA()
fpioa.set_function(LED1_PIN_NUM, FPIOA.GPIO6)
fpioa.set_function(LED2_PIN_NUM, FPIOA.GPIO42)


led1 = Pin(LED1_PIN_NUM, Pin.OUT)
led2 = Pin(LED2_PIN_NUM, Pin.OUT)
led1.value(LED_OFF); led2.value(LED_OFF)
reset_btn = Pin(RESET_BTN_PIN_NUM, Pin.IN, Pin.PULL_UP)

# 报警状态机
alarm_toggle = False
last_flash_time = time.ticks_ms()

def trigger_alarm_step():
    """执行双灯交替爆闪"""
    global alarm_toggle, last_flash_time
    current_time = time.ticks_ms()
    if time.ticks_diff(current_time, last_flash_time) > 200:
        alarm_toggle = not alarm_toggle
        last_flash_time = current_time
        if alarm_toggle:
            led1.value(LED_ON); led2.value(LED_OFF)
        else:
            led1.value(LED_OFF); led2.value(LED_ON)

def stop_alarm():
    """彻底熄灭双灯"""
    led1.value(LED_OFF); led2.value(LED_OFF)

def save_fire_evidence(img, label_text):
    """保存火灾瞬间的照片和日志到 SD 卡"""
    t = time.localtime()
    timestamp = f"{t[0]}{t[1]:02d}{t[2]:02d}_{t[3]:02d}{t[4]:02d}{t[5]:02d}"
    img_path = f"/sdcard/fire_event_{timestamp}.jpg"
    try:
        if hasattr(img, 'save'):
            img.save(img_path)
        with open("/sdcard/fire_log.txt", "a") as f:
            f.write(f"[{timestamp}] FIRE ALERT! Detected: {label_text}, Image: {img_path}\n")
        print(f"📁 [存证成功] 火灾抓拍已保存至: {img_path}")
    except Exception as e:
        print(f"❌ SD卡写入失败: {e}")

# ==========================================
# ⚡ 二、 图像预处理辅助函数
# ==========================================
display_mode = "lcd" # 强制使用 LCD
if display_mode == "lcd":
    DISPLAY_WIDTH = ALIGN_UP(800, 16)
    DISPLAY_HEIGHT = 480
else:
    DISPLAY_WIDTH = ALIGN_UP(1920, 16)
    DISPLAY_HEIGHT = 1080

OUT_RGB888P_WIDTH = ALIGN_UP(640, 16)
OUT_RGB888P_HEIGH = 360

root_path = "/sdcard/mp_deployment_source/"
config_path = root_path + "deploy_config.json"

def two_side_pad_param(input_size, output_size):
    ratio_w = output_size[0] / input_size[0]
    ratio_h = output_size[1] / input_size[1]
    ratio = min(ratio_w, ratio_h)
    new_w = int(ratio * input_size[0])
    new_h = int(ratio * input_size[1])
    dw = (output_size[0] - new_w) / 2
    dh = (output_size[1] - new_h) / 2
    top = int(round(dh - 0.1))
    bottom = int(round(dh + 0.1))
    left = int(round(dw - 0.1))
    right = int(round(dw - 0.1))
    return top, bottom, left, right, ratio

def read_deploy_config(config_path):
    with open(config_path, "r") as json_file:
        try:
            config = ujson.load(json_file)
        except ValueError as e:
            print("JSON 解析错误:", e)
    return config

# ==========================================
# ⚡ 三、 核心检测主程序
# ==========================================
def detection():
    print("==== 🚀 火焰检测系统启动 ====")
    deploy_conf = read_deploy_config(config_path)
    kmodel_name = deploy_conf["kmodel_path"]
    labels = deploy_conf["categories"]
    confidence_threshold = deploy_conf["confidence_threshold"]
    nms_threshold = deploy_conf["nms_threshold"]
    img_size = deploy_conf["img_size"]
    num_classes = deploy_conf["num_classes"]
    color_four = get_colors(num_classes)
    nms_option = deploy_conf["nms_option"]
    model_type = deploy_conf["model_type"]

    if model_type == "AnchorBaseDet":
        anchors = deploy_conf["anchors"][0] + deploy_conf["anchors"][1] + deploy_conf["anchors"][2]

    kmodel_frame_size = img_size
    frame_size = [OUT_RGB888P_WIDTH, OUT_RGB888P_HEIGH]
    strides = [8, 16, 32]

    top, bottom, left, right, ratio = two_side_pad_param(frame_size, kmodel_frame_size)

    kpu = nn.kpu()
    kpu.load_kmodel(root_path + kmodel_name)

    ai2d = nn.ai2d()
    ai2d.set_dtype(nn.ai2d_format.NCHW_FMT, nn.ai2d_format.NCHW_FMT, np.uint8, np.uint8)
    ai2d.set_pad_param(True, [0, 0, 0, 0, top, bottom, left, right], 0, [114, 114, 114])
    ai2d.set_resize_param(True, nn.interp_method.tf_bilinear, nn.interp_mode.half_pixel)
    ai2d_builder = ai2d.build([1, 3, OUT_RGB888P_HEIGH, OUT_RGB888P_WIDTH], [1, 3, kmodel_frame_size[1], kmodel_frame_size[0]])

    sensor = Sensor()
    sensor.reset()
    sensor.set_hmirror(False)
    sensor.set_vflip(False)
    sensor.set_framesize(width=DISPLAY_WIDTH, height=DISPLAY_HEIGHT)
    sensor.set_pixformat(PIXEL_FORMAT_YUV_SEMIPLANAR_420)
    sensor.set_framesize(width=OUT_RGB888P_WIDTH, height=OUT_RGB888P_HEIGH, chn=CAM_CHN_ID_2)
    sensor.set_pixformat(PIXEL_FORMAT_RGB_888_PLANAR, chn=CAM_CHN_ID_2)

    sensor_bind_info = sensor.bind_info(x=0, y=0, chn=CAM_CHN_ID_0)
    Display.bind_layer(**sensor_bind_info, layer=Display.LAYER_VIDEO1)

    if display_mode == "lcd":
        Display.init(Display.ST7701, to_ide=True)
    else:
        Display.init(Display.LT9611, to_ide=True)

    osd_img = image.Image(DISPLAY_WIDTH, DISPLAY_HEIGHT, image.ARGB8888)
    MediaManager.init()
    sensor.run()

    data = np.ones((1, 3, kmodel_frame_size[1], kmodel_frame_size[0]), dtype=np.uint8)
    ai2d_output_tensor = nn.from_numpy(data)

    # 报警全局状态锁定
    system_alarm_locked = False
    alarm_triggered_status = False

    print("系统准备就绪。等待检测火焰...")

    try:
        while True:
            # --- 1. 物理按键复位逻辑 ---
            if reset_btn.value() == 0:
                print("\n🔄 [系统提示] 检测到复位键按下，解除火灾警报！")
                system_alarm_locked = False
                alarm_triggered_status = False
                stop_alarm()

            rgb888p_img = sensor.snapshot(chn=CAM_CHN_ID_2)
            if rgb888p_img.format() == image.RGBP888:
                ai2d_input = rgb888p_img.to_numpy_ref()
                ai2d_input_tensor = nn.from_numpy(ai2d_input)
                ai2d_builder.run(ai2d_input_tensor, ai2d_output_tensor)
                kpu.set_input_tensor(0, ai2d_output_tensor)
                kpu.run()

                results = []
                for i in range(kpu.outputs_size()):
                    out_data = kpu.get_output_tensor(i)
                    result = out_data.to_numpy()
                    result = result.reshape((result.shape[0] * result.shape[1] * result.shape[2] * result.shape[3]))
                    del out_data
                    results.append(result)

                det_boxes = aicube.anchorbasedet_post_process(
                    results[0], results[1], results[2], kmodel_frame_size, frame_size,
                    strides, num_classes, confidence_threshold, nms_threshold, anchors, nms_option,
                )

                osd_img.clear()

                # --- 2. 绘制常规识别框并判断是否报警 ---
                is_fire_detected = False
                detected_label = ""

                if det_boxes:
                    for det_boxe in det_boxes:
                        x1, y1, x2, y2 = det_boxe[2], det_boxe[3], det_boxe[4], det_boxe[5]
                        x = int(x1 * DISPLAY_WIDTH // OUT_RGB888P_WIDTH)
                        y = int(y1 * DISPLAY_HEIGHT // OUT_RGB888P_HEIGH)
                        w = int((x2 - x1) * DISPLAY_WIDTH // OUT_RGB888P_WIDTH)
                        h = int((y2 - y1) * DISPLAY_HEIGHT // OUT_RGB888P_HEIGH)

                        osd_img.draw_rectangle(x, y, w, h, color=color_four[det_boxe[0]][1:])

                        # 仅保留标签名称
                        text = labels[det_boxe[0]]
                        osd_img.draw_string_advanced(x, y - 40, 32, text, color=color_four[det_boxe[0]][1:])

                        is_fire_detected = True
                        detected_label = text

                # --- 3. 触发全局自锁报警 ---
                if is_fire_detected:
                    system_alarm_locked = True
                    if not alarm_triggered_status:
                        print(f"🚨🚨🚨 [火灾警报] 检测到 {detected_label}！系统已被锁定！")
                        alarm_triggered_status = True
                        save_fire_evidence(rgb888p_img, detected_label)

                # --- 4. 渲染报警特效 ---
                if system_alarm_locked:
                    trigger_alarm_step() # 双灯爆闪
                    # 绘制霸屏红框盖住原本的画面
                    osd_img.draw_rectangle(0, 0, DISPLAY_WIDTH, DISPLAY_HEIGHT, color=(255,255,0,0), thickness=25)
                    osd_img.draw_string_advanced(100, 100, 80, "!!! FIRE ALERT !!!", color=(255,255,0,0))
                else:
                    stop_alarm()

                Display.show_image(osd_img, 0, 0, Display.LAYER_OSD3)
                gc.collect()

            rgb888p_img = None

    except KeyboardInterrupt:
        print("用户终止程序")
    finally:
        stop_alarm()
        sensor.stop()
        Display.deinit()
        MediaManager.deinit()
        gc.collect()
        time.sleep(1)
        nn.shrink_memory_pool()
        print("det_infer end")
        return 0

if __name__ == "__main__":
    detection()
