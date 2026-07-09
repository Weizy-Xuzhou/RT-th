'''
项目名称：智御微核 - 边缘端综合检测系统 
核心功能与高级特性：
1. 双向纠错异常追踪 (YOLOv5 + YOLOv8 Pose) + 火焰检测 (AnchorBaseDet)。
2. OSD 工业看板：实时显示 FPS、剩余内存、运行时长。
3. (Telemetry)：每 3 秒下发包含设备健康度的 JSON。
4. 双向指令通道 (C2)：完美适配 K230 UART 驱动，无阻塞监听。
5. 【显式反馈】补全了所有的 print() 终端打印，便于电脑端监控调试。
6. 共享 PipeLine 图像管线，极限保压 1080P 分辨率。
'''
import gc
import os
import time
import aicube
import aidemo
import image
import nncase_runtime as nn
import ujson
import ulab.numpy as np
from libs.PipeLine import PipeLine, ScopedTiming
from libs.AIBase import AIBase
from libs.AI2D import Ai2d
from libs.Utils import *
from media.media import *
from machine import Pin, FPIOA, UART

# ==========================================
# 一、 硬件外设与端边通信配置
# ==========================================
LED1_PIN_NUM = 6
LED2_PIN_NUM = 42
RESET_BTN_PIN_NUM = 13
LED_ON = 0
LED_OFF = 1

# 解锁 GPIO 6 和 42
fpioa = FPIOA()
fpioa.set_function(LED1_PIN_NUM, FPIOA.GPIO6)
fpioa.set_function(LED2_PIN_NUM, FPIOA.GPIO42)

led1 = Pin(LED1_PIN_NUM, Pin.OUT)
led2 = Pin(LED2_PIN_NUM, Pin.OUT)
led1.value(LED_OFF); led2.value(LED_OFF)
reset_btn = Pin(RESET_BTN_PIN_NUM, Pin.IN, Pin.PULL_UP)

# 配置物理串口端边通信 (TX: Pin 3, RX: Pin 4)
fpioa.set_function(3, fpioa.UART1_TXD)
fpioa.set_function(4, fpioa.UART1_RXD)
uart1 = UART(UART.UART1, baudrate=115200, bits=UART.EIGHTBITS, parity=UART.PARITY_NONE, stop=UART.STOPBITS_ONE, timeout=0)

# --- 报警动作状态机 ---
alarm_toggle = False
last_flash_time = time.ticks_ms()

def trigger_alarm_step():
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
    led1.value(LED_OFF); led2.value(LED_OFF)

# --- 综合事件极速纯文本存证 ---
def save_event_evidence(event_type, detail_info):
    t = time.localtime()
    time_str = f"{t[0]}-{t[1]:02d}-{t[2]:02d} {t[3]:02d}:{t[4]:02d}:{t[5]:02d}"
    try:
        with open("/sdcard/event_log.txt", "a") as f:
            f.write(f"[{time_str}] ALERT: {event_type} | Detail: {detail_info}\n")
    except Exception as e:
        pass

# ==========================================
#  二、 跌倒追踪器 
# ==========================================
class SimpleTracker:
    def __init__(self, max_disappeared=10, max_distance=150):
        self.next_id = 0
        self.objects = {}
        self.max_disappeared = max_disappeared
        self.max_distance_sq = max_distance ** 2
        self.FALL_TRIGGER = 1 # 1帧触发

    def register(self, centroid, box):
        self.objects[self.next_id] = {'centroid': centroid, 'missed': 0, 'fall_frames': 0, 'box': box, 'state': 'NORMAL', 'reason': ''}
        self.next_id += 1

    def deregister(self, object_id):
        if object_id in self.objects:
            del self.objects[object_id]

    def update(self, rects, labels_name):
        if not rects:
            for obj_id in list(self.objects.keys()):
                if obj_id in self.objects:
                    self.objects[obj_id]['missed'] += 1
                    if self.objects[obj_id]['missed'] > self.max_disappeared:
                        self.deregister(obj_id)
            return self.objects

        input_centroids, input_data = [], []
        for box in rects:
            cls_id = int(box[0])
            if cls_id >= len(labels_name): continue
            x1, y1, x2, y2 = box[2], box[3], box[4], box[5]
            cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
            aspect_ratio = (x2 - x1) / (y2 - y1) if (y2 - y1) > 0 else 1

            is_falling_real = False
            trigger_reason = ""
            if labels_name[cls_id] == "Fall":
                if aspect_ratio >= 0.45:
                    is_falling_real = True
                    trigger_reason = "AI_Model_Detect"
            else:
                if aspect_ratio > 1.5:
                    is_falling_real = True
                    trigger_reason = "Physical_Ratio_Override"

            input_centroids.append((cx, cy))
            input_data.append({'box': box, 'is_falling': is_falling_real, 'reason': trigger_reason})

        if len(self.objects) == 0:
            for i in range(len(input_centroids)):
                self.register(input_centroids[i], input_data[i]['box'])
        else:
            object_ids = list(self.objects.keys())
            object_centroids = [self.objects[obj_id]['centroid'] for obj_id in object_ids if obj_id in self.objects]
            D = []
            for obj_cent in object_centroids:
                row = []
                for inp_cent in input_centroids:
                    row.append((obj_cent[0] - inp_cent[0])**2 + (obj_cent[1] - inp_cent[1])**2)
                D.append(row)

            used_rows, used_cols = set(), set()
            while len(used_rows) < len(object_centroids) and len(used_cols) < len(input_centroids):
                min_val, min_r, min_c = float('inf'), -1, -1
                for r in range(len(D)):
                    if r in used_rows: continue
                    for c in range(len(D[r])):
                        if c in used_cols: continue
                        if D[r][c] < min_val:
                            min_val, min_r, min_c = D[r][c], r, c
                if min_r == -1 or min_val > self.max_distance_sq: break

                obj_id = object_ids[min_r]
                if obj_id in self.objects:
                    self.objects[obj_id]['centroid'] = input_centroids[min_c]
                    self.objects[obj_id]['box'] = input_data[min_c]['box']
                    self.objects[obj_id]['missed'] = 0
                    if input_data[min_c]['is_falling']:
                        self.objects[obj_id]['fall_frames'] += 1
                        self.objects[obj_id]['reason'] = input_data[min_c]['reason']
                    else:
                        self.objects[obj_id]['fall_frames'] = 0

                    if self.objects[obj_id]['fall_frames'] >= self.FALL_TRIGGER:
                        self.objects[obj_id]['state'] = 'ALARM'
                    else:
                        self.objects[obj_id]['state'] = 'NORMAL'
                used_rows.add(min_r); used_cols.add(min_c)

            for r in range(len(object_centroids)):
                if r not in used_rows and object_ids[r] in self.objects:
                    self.objects[object_ids[r]]['missed'] += 1
                    if self.objects[object_ids[r]]['missed'] > self.max_disappeared: self.deregister(object_ids[r])
            for c in range(len(input_centroids)):
                if c not in used_cols: self.register(input_centroids[c], input_data[c]['box'])
        return self.objects

# ==========================================
#  三、 模型类 definition 与重构
# ==========================================
def read_deploy_config(config_path):
    with open(config_path, "r") as json_file:
        return ujson.load(json_file)

class FireDetectionApp(AIBase):
    def __init__(self, config_path, rgb888p_size=[1920, 1080], display_size=[800, 480], debug_mode=0):
        deploy_conf = read_deploy_config(config_path)
        self.kmodel_path = "/sdcard/mp_deployment_source/" + deploy_conf["kmodel_path"]
        self.model_input_size = deploy_conf["img_size"]
        self.labels = deploy_conf["categories"]
        self.anchors = deploy_conf["anchors"][0] + deploy_conf["anchors"][1] + deploy_conf["anchors"][2]
        self.confidence_threshold = deploy_conf["confidence_threshold"]
        self.nms_threshold = deploy_conf["nms_threshold"]
        self.strides = [8, 16, 32]
        self.color_four = get_colors(len(self.labels))

        super().__init__(self.kmodel_path, self.model_input_size, rgb888p_size, debug_mode)
        self.rgb888p_size = [ALIGN_UP(rgb888p_size[0], 16), rgb888p_size[1]]
        self.display_size = [ALIGN_UP(display_size[0], 16), display_size[1]]

        self.ai2d = Ai2d(debug_mode)
        self.ai2d.set_ai2d_dtype(nn.ai2d_format.NCHW_FMT, nn.ai2d_format.NCHW_FMT, np.uint8, np.uint8)

    def config_preprocess(self, input_image_size=None):
        ai2d_input_size = input_image_size if input_image_size else self.rgb888p_size
        top, bottom, left, right = self.get_padding_param()
        self.ai2d.pad([0, 0, 0, 0, top, bottom, left, right], 0, [114, 114, 114])
        self.ai2d.resize(nn.interp_method.tf_bilinear, nn.interp_mode.half_pixel)
        self.ai2d.build([1, 3, ai2d_input_size[1], ai2d_input_size[0]], [1, 3, self.model_input_size[1], self.model_input_size[0]])

    def postprocess(self, results):
        return aicube.anchorbasedet_post_process(
            results[0], results[1], results[2], self.model_input_size, self.rgb888p_size,
            self.strides, len(self.labels), self.confidence_threshold, self.nms_threshold, self.anchors, False
        )

    def get_padding_param(self):
        ratio = min(self.model_input_size[0] / self.rgb888p_size[0], self.model_input_size[1] / self.rgb888p_size[1])
        new_w, new_h = int(ratio * self.rgb888p_size[0]), int(ratio * self.rgb888p_size[1])
        dw, dh = (self.model_input_size[0] - new_w) / 2, (self.model_input_size[1] - new_h) / 2
        return int(round(dh - 0.1)), int(round(dh + 0.1)), int(round(dw - 0.1)), int(round(dw - 0.1))

    def draw_fire_boxes(self, pl, det_boxes):
        is_fire_detected, detected_label = False, ""
        if det_boxes:
            for box in det_boxes:
                switch_x1, y1, x2, y2 = box[2], box[3], box[4], box[5]
                x = int(switch_x1 * self.display_size[0] // self.rgb888p_size[0])
                y = int(y1 * self.display_size[1] // self.rgb888p_size[1])
                w = int((x2 - switch_x1) * self.display_size[0] // self.rgb888p_size[0])
                h = int((y2 - y1) * self.display_size[1] // self.rgb888p_size[1])
                color = self.color_four[box[0]][1:]

                pl.osd_img.draw_rectangle(x, y, w, h, color=color, thickness=2)
                text = self.labels[box[0]]
                pl.osd_img.draw_string_advanced(x, y - 30, 24, f"{text}", color=color)

                is_fire_detected = True
                detected_label = text
        return is_fire_detected, detected_label

class FallDetectionApp(AIBase):
    def __init__(self, kmodel_path, model_input_size, labels, anchors, confidence_threshold=0.2, nms_threshold=0.5, rgb888p_size=[1920,1080], display_size=[800,480], debug_mode=0):
        super().__init__(kmodel_path, model_input_size, rgb888p_size, debug_mode)
        self.model_input_size = model_input_size; self.labels = labels; self.anchors = anchors; self.strides = [8,16,32]
        self.confidence_threshold = confidence_threshold; self.nms_threshold = nms_threshold
        self.rgb888p_size = [ALIGN_UP(rgb888p_size[0], 16), rgb888p_size[1]]; self.display_size = [ALIGN_UP(display_size[0], 16), display_size[1]]
        self.ui_colors = {'NORMAL': (255, 0, 255, 0), 'ALARM': (255, 255, 0, 0)}
        self.ai2d = Ai2d(debug_mode)
        self.ai2d.set_ai2d_dtype(nn.ai2d_format.NCHW_FMT, nn.ai2d_format.NCHW_FMT, np.uint8, np.uint8)

    def config_preprocess(self, input_image_size=None):
        ai2d_input_size = input_image_size if input_image_size else self.rgb888p_size
        top, bottom, left, right = self.get_padding_param()
        self.ai2d.pad([0,0,0,0,top,bottom,left,right], 0, [0,0,0])
        self.ai2d.resize(nn.interp_method.tf_bilinear, nn.interp_mode.half_pixel)
        self.ai2d.build([1,3,ai2d_input_size[1],ai2d_input_size[0]],[1,3,self.model_input_size[1],self.model_input_size[0]])

    def postprocess(self, results):
        return aicube.anchorbasedet_post_process(results[0], results[1], results[2], self.model_input_size, self.rgb888p_size, self.strides, len(self.labels), self.confidence_threshold, self.nms_threshold, self.anchors, False)

    def draw_tracked_objects(self, pl, tracked_objects):
        disp_w, disp_h, img_w, img_h = self.display_size[0], self.display_size[1], self.rgb888p_size[0], self.rgb888p_size[1]
        for obj_id, data in tracked_objects.items():
            if data['missed'] > 0: continue
            box, state = data['box'], data['state']
            color = self.ui_colors.get(state, (255,255,255,255))
            x1, y1 = int(box[2] * disp_w // img_w), int(box[3] * disp_h // img_h)
            x2, y2 = int(box[4] * disp_w // img_w), int(box[5] * disp_h // img_h)
            pl.osd_img.draw_rectangle(x1, y1, x2-x1, y2-y1, color=color, thickness=2)
            pl.osd_img.draw_string_advanced(x1, y1-30, 24, f"Fall_ID:{obj_id}", color=color)

    def get_padding_param(self):
        ratio = min(self.model_input_size[0] / self.rgb888p_size[0], self.model_input_size[1] / self.rgb888p_size[1])
        new_w, new_h = int(ratio * self.rgb888p_size[0]), int(ratio * self.rgb888p_size[1])
        dw, dh = (self.model_input_size[0] - new_w) / 2, (self.model_input_size[1] - new_h) / 2
        return int(dh), int(dh), int(dw), int(dw)

class PersonKeyPointApp(AIBase):
    def __init__(self,kmodel_path,model_input_size,confidence_threshold=0.2,nms_threshold=0.5,rgb888p_size=[1920,1080],display_size=[800,480],debug_mode=0):
        super().__init__(kmodel_path,model_input_size,rgb888p_size,debug_mode)
        self.model_input_size=model_input_size; self.confidence_threshold=confidence_threshold; self.nms_threshold=nms_threshold
        self.rgb888p_size=[ALIGN_UP(rgb888p_size[0],16),rgb888p_size[1]]; self.display_size=[ALIGN_UP(display_size[0],16),display_size[1]]
        self.SKELETON = [(16,14),(14,12),(17,15),(15,13),(12,13),(6,12),(7,13),(6,7),(6,8),(7,9),(8,10),(9,11),(2,3),(1,2),(1,3),(2,4),(3,5),(4,6),(5,7)]
        self.LIMB_COLORS = [(255,51,153,255)]*19; self.KPS_COLORS = [(255,0,255,0)]*17
        self.ai2d=Ai2d(debug_mode)
        self.ai2d.set_ai2d_dtype(nn.ai2d_format.NCHW_FMT,nn.ai2d_format.NCHW_FMT,np.uint8, np.uint8)

    def config_preprocess(self,input_image_size=None):
        ai2d_input_size = input_image_size if input_image_size else self.rgb888p_size
        top,bottom,left,right = self.get_padding_param()
        self.ai2d.pad([0,0,0,0,top,bottom,left,right],0,[0,0,0])
        self.ai2d.resize(nn.interp_method.tf_bilinear, nn.interp_mode.half_pixel)
        self.ai2d.build([1,3,ai2d_input_size[1],ai2d_input_size[0]],[1,3,self.model_input_size[1],self.model_input_size[0]])

    def postprocess(self,results):
        return aidemo.person_kp_postprocess(results[0],[self.rgb888p_size[1],self.rgb888p_size[0]],self.model_input_size,self.confidence_threshold,self.nms_threshold)

    def draw_result(self,pl,res):
        if not res[0]: return
        kpses = res[1]; disp_w, disp_h, img_w, img_h = self.display_size[0], self.display_size[1], self.rgb888p_size[0], self.rgb888p_size[1]
        for i in range(len(res[0])):
            for k in range(17):
                kps_x,kps_y,kps_s = round(kpses[i][k][0]),round(kpses[i][k][1]),kpses[i][k][2]
                if kps_s>0: pl.osd_img.draw_circle(int(kps_x * disp_w // img_w), int(kps_y * disp_h // img_h), 4, self.KPS_COLORS[k], 2)
            for k in range(len(self.SKELETON)):
                ske = self.SKELETON[k]; s1, s2 = kpses[i][ske[0]-1][2], kpses[i][ske[1]-1][2]
                if s1>0 and s2>0:
                    x1, y1 = int(kpses[i][ske[0]-1][0] * disp_w // img_w), int(kpses[i][ske[0]-1][1] * disp_h // img_h)
                    x2, y2 = int(kpses[i][ske[1]-1][0] * disp_w // img_w), int(kpses[i][ske[1]-1][1] * disp_h // img_h)
                    pl.osd_img.draw_line(x1,y1,x2,y2,self.LIMB_COLORS[k],2)

    def get_padding_param(self):
        ratio = min(self.model_input_size[0]/self.rgb888p_size[0], self.model_input_size[1]/self.rgb888p_size[1])
        dw, dh = (self.model_input_size[0] - int(ratio*self.rgb888p_size[0]))//2, (self.model_input_size[1] - int(ratio*self.rgb888p_size[1]))//2
        return int(dh),int(dh),int(dw),int(dw)

# ==========================================
#  四、 融合主程序
# ==========================================
if __name__ == "__main__":
    display_mode = "lcd"
    display_size = [800,480]
    rgb888p_size = [1920,1080]

    # 模型路径定义
    FALL_MODEL = "/sdcard/examples/kmodel/yolov5n-falldown.kmodel"
    POSE_MODEL = "/sdcard/examples/kmodel/yolov8n-pose.kmodel"
    FIRE_CONFIG = "/sdcard/mp_deployment_source/deploy_config.json"

    LABELS_FALL = ["Fall", "NoFall"]
    ANCHORS_FALL = [10,13,16,30,33,23,30,61,62,45,59,119,116,90,156,198,373,326]

    # 初始化统一管线
    pl = PipeLine(rgb888p_size, display_size, display_mode)
    pl.create()

    # 初始化三个模型
    fire_det = FireDetectionApp(FIRE_CONFIG, rgb888p_size, display_size)
    fire_det.config_preprocess()

    fall_det = FallDetectionApp(FALL_MODEL, [640,640], LABELS_FALL, ANCHORS_FALL, 0.35, 0.45, rgb888p_size, display_size)
    fall_det.config_preprocess()

    pose_det = PersonKeyPointApp(POSE_MODEL, [320,320], 0.2, 0.5, rgb888p_size, display_size)
    pose_det.config_preprocess()

    tracker = SimpleTracker(max_disappeared=8, max_distance=150)

    print("\n==================================================")
    print(" 智御微核：边缘多灾情综合感知系统启动成功！")
    print(" UART 通信已就绪，正在监听指令...")
    print("==================================================\n")

    # 告警全局状态
    system_alarm_locked = False
    fall_alarm_triggered_ids = {}
    fire_alarm_triggered = False

    #  遥测数据初始化 (Telemetry)
    sys_start_time = time.ticks_ms()
    last_heartbeat_time = time.ticks_ms()
    last_fps_time = time.ticks_ms()
    frames_count = 0
    current_fps = 0.0

    try:
        while True:
            # 1. 抓取画面
            img = pl.get_frame()
            pl.osd_img.clear()
            current_time = time.ticks_ms()

            #  2. 双向通信：监听主控指令
            try:
                recv_bytes = uart1.read()
                if recv_bytes:
                    recv_data = recv_bytes.decode('utf-8').strip()
                    if "clear" in recv_data:
                        print(f"[{time.ticks_ms()/1000:.1f}s] 收到主控指令: clear -> 已清空所有物理警报！")
                        system_alarm_locked = False
                        fire_alarm_triggered = False
                        fall_alarm_triggered_ids.clear()
                        stop_alarm()
                        for k in tracker.objects:
                            tracker.objects[k]['state'] = 'NORMAL'
                            tracker.objects[k]['fall_frames'] = 0
                        save_event_evidence("remote_cmd", "clear_alarm")
                    elif "ping" in recv_data:
                        print(f"[{time.ticks_ms()/1000:.1f}s]  收到主控指令: ping -> 返回系统状态")
                        uart1.write(ujson.dumps({"event": "pong", "status": "ALARM" if system_alarm_locked else "NORMAL"}) + "\n")
            except Exception:
                pass

            #  3. 健康遥测：心跳包打印与发送
            if time.ticks_diff(current_time, last_heartbeat_time) > 3000:
                mem_free_kb = gc.mem_free() // 1024
                heartbeat_payload = {
                    "project": "智御微核",
                    "node": "K230_Edge",
                    "event": "heartbeat",
                    "fps": round(current_fps, 1),
                    "mem_free_kb": mem_free_kb,
                    "alarm_locked": system_alarm_locked
                }
                json_str = ujson.dumps(heartbeat_payload)
                print(f" [系统遥测] UART 发送心跳数据: {json_str}")
                uart1.write(json_str + "\n")
                last_heartbeat_time = current_time

            # 4. 物理按键复位逻辑
            if reset_btn.value() == 0:
                print(f"[{time.ticks_ms()/1000:.1f}s]  物理按键被触发，解除所有综合警报！")
                system_alarm_locked = False
                fire_alarm_triggered = False
                fall_alarm_triggered_ids.clear()
                stop_alarm()
                for k in tracker.objects:
                    tracker.objects[k]['state'] = 'NORMAL'
                    tracker.objects[k]['fall_frames'] = 0

            # 5. 三重模型并行推理
            fire_res = fire_det.run(img)
            fall_res = fall_det.run(img)
            pose_res = pose_det.run(img)

            # 6. 逻辑处理与 OSD 绘制
            tracked_falls = tracker.update(fall_res, LABELS_FALL)
            pose_det.draw_result(pl, pose_res)
            fall_det.draw_tracked_objects(pl, tracked_falls)

            # 绘制火焰框
            is_fire_detected, fire_label = fire_det.draw_fire_boxes(pl, fire_res)

            # 7. 综合告警判定引擎 (控制台高亮打印)
            if is_fire_detected:
                system_alarm_locked = True
                if not fire_alarm_triggered:
                    fire_alarm_triggered = True
                    save_event_evidence("fire_alert", fire_label)
                    payload = {"project": "智御微核", "node": "K230_Vision_Edge", "event": "fire_alert", "label": fire_label}
                    json_str = ujson.dumps(payload)
                    print(f"\n🔥🔥🔥 [危急灾情] 检测到火灾: {fire_label} | UART 下发: {json_str}\n")
                    uart1.write(json_str + "\n")

            for obj_id, data in tracked_falls.items():
                if data["state"] == "ALARM":
                    system_alarm_locked = True
                    if not fall_alarm_triggered_ids.get(obj_id, False):
                        fall_alarm_triggered_ids[obj_id] = True
                        save_event_evidence("fall_alert", data['reason'])
                        payload = {"project": "智御微核", "node": "K230_Vision_Edge", "event": "fall_alert", "label": f"person_id_{obj_id}", "reason": data['reason']}
                        json_str = ujson.dumps(payload)
                        print(f"\n⚠️⚠️⚠️ [危急灾情] 检测到跌倒 (ID:{obj_id}, 诱因:{data['reason']}) | UART 下发: {json_str}\n")
                        uart1.write(json_str + "\n")

            #  8. OSD 数据看板渲染
            frames_count += 1
            if time.ticks_diff(current_time, last_fps_time) >= 1000:
                current_fps = frames_count * 1000.0 / time.ticks_diff(current_time, last_fps_time)
                frames_count = 0
                last_fps_time = current_time

            uptime_sec = time.ticks_diff(current_time, sys_start_time) // 1000
            mem_kb = gc.mem_free() // 1024

            pl.osd_img.draw_rectangle(10, 10, 300, 160, color=(150, 0, 0, 0), thickness=-1)

            sys_color = (255, 255, 0, 0) if system_alarm_locked else (255, 0, 255, 0)
            sys_str = "[SYS: ALARM_LOCKED]" if system_alarm_locked else "[SYS: STANDBY_NORMAL]"

            pl.osd_img.draw_string_advanced(20, 20, 24, "NODE: K230-EDGE-AI", color=(255, 0, 255, 255))
            pl.osd_img.draw_string_advanced(20, 50, 24, sys_str, color=sys_color)
            pl.osd_img.draw_string_advanced(20, 80, 24, f"UPTIME: {uptime_sec} Sec", color=(255, 200, 200, 200))
            pl.osd_img.draw_string_advanced(20, 110, 24, f"FPS: {current_fps:.1f}", color=(255, 0, 255, 0))
            pl.osd_img.draw_string_advanced(20, 140, 24, f"MEM_FREE: {mem_kb} KB", color=(255, 255, 255, 0))

            # 9. 物理反馈渲染
            if system_alarm_locked:
                trigger_alarm_step()
                pl.osd_img.draw_rectangle(0, 0, display_size[0], display_size[1], color=(255,255,0,0), thickness=25)
                alert_text = "!!! MULTI-HAZARD ALERT !!!" if (fire_alarm_triggered and len(fall_alarm_triggered_ids)>0) else ("!!! FIRE ALERT !!!" if fire_alarm_triggered else "!!! FALL ALERT !!!")
                pl.osd_img.draw_string_advanced(100, 250, 70, alert_text, color=(255,255,0,0))
            else:
                stop_alarm()

            pl.show_image()

            gc.collect()
            nn.shrink_memory_pool()

    except KeyboardInterrupt:
        print("\n 用户终止程序")
    finally:
        stop_alarm()
        pl.destroy()
