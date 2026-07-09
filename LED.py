'''
项目名称：K230 跌倒检测 + 物理自锁报警 (极致灵敏版)
核心修复：
1. 移除 2 帧缓冲，改回 1 帧秒触发，彻底消灭“卡黄框”现象。
2. 放宽物理否决条件 (aspect_ratio < 0.45)，最大程度保留模型的灵敏度。
'''
from libs.PipeLine import PipeLine, ScopedTiming
from libs.AIBase import AIBase
from libs.AI2D import Ai2d
from media.media import *
import time, gc, os, nncase_runtime as nn, ulab.numpy as np, aicube, aidemo
from machine import Pin, FPIOA

# ==========================================
# ⚡ 一、 硬件外设配置
# ==========================================
LED1_PIN_NUM = 6
LED2_PIN_NUM = 42
RESET_BTN_PIN_NUM = 13

LED_ON = 0
LED_OFF = 1

# 夺回 GPIO 6 控制权
fpioa = FPIOA()
fpioa.set_function(LED1_PIN_NUM, FPIOA.GPIO6)
fpioa.set_function(LED2_PIN_NUM, FPIOA.GPIO42)

led1 = Pin(LED1_PIN_NUM, Pin.OUT)
led2 = Pin(LED2_PIN_NUM, Pin.OUT)
led1.value(LED_OFF)
led2.value(LED_OFF)

reset_btn = Pin(RESET_BTN_PIN_NUM, Pin.IN, Pin.PULL_UP)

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

# --- SD卡事件存证 ---
def save_event_evidence(img, obj_id, reason):
    t = time.localtime()
    timestamp = f"{t[0]}{t[1]:02d}{t[2]:02d}_{t[3]:02d}{t[4]:02d}{t[5]:02d}"
    try:
        if hasattr(img, 'save'):
            img_path = f"/sdcard/fall_event_{timestamp}_id{obj_id}.jpg"
            img.save(img_path)
        else:
            img_path = "No_Image_Saved_(ndarray)"

        with open("/sdcard/fall_log.txt", "a") as f:
            f.write(f"[{timestamp}] ALERT! Target_ID: {obj_id}, Reason: {reason}, Image: {img_path}\n")
    except Exception as e:
        print("❌ SD卡写入失败:", e)


# ==========================================
# 🧠 二、 双向纠错跌倒追踪器 (极致灵敏版)
# ==========================================
class SimpleTracker:
    def __init__(self, max_disappeared=10, max_distance=150):
        self.next_id = 0
        self.objects = {}
        self.max_disappeared = max_disappeared
        self.max_distance_sq = max_distance ** 2
        # 【极致灵敏】：1 帧直接触发，消灭黄框！
        self.FALL_TRIGGER = 1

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

        input_centroids = []
        input_data = []
        for box in rects:
            cls_id = int(box[0])
            if cls_id >= len(labels_name): continue

            x1, y1, x2, y2 = box[2], box[3], box[4], box[5]
            cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0

            # 计算物理宽高比
            w, h = (x2 - x1), (y2 - y1)
            aspect_ratio = w / h if h > 0 else 1

            is_falling_model = (labels_name[cls_id] == "Fall")
            is_falling_real = False
            trigger_reason = ""

            # 👇 【放宽的物理纠错逻辑】 👇
            if is_falling_model:
                # 只有当人笔直站立 (比例小于0.45) 时，才否决模型的跌倒判断
                if aspect_ratio < 0.45:
                    is_falling_real = False
                else:
                    is_falling_real = True
                    trigger_reason = "AI_Model_Detect"
            else:
                # 如果模型没认出跌倒，但人已经完全躺下 (比例>1.5)，强行拉响警报！
                if aspect_ratio > 1.5:
                    is_falling_real = True
                    trigger_reason = "Physical_Ratio_Override"
            # 👆 ========================================= 👆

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
                    dist_sq = (obj_cent[0] - inp_cent[0])**2 + (obj_cent[1] - inp_cent[1])**2
                    row.append(dist_sq)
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
                        self.objects[obj_id]['fall_frames'] = 0 # 没跌倒直接清零

                    # 因为 TRIGGER = 1，所以这里只要判断 >= 1 就会直接 ALARM，不会再有 WARNING (黄框)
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
# 三、模型类定义 (保持不变)
# ==========================================
class FallDetectionApp(AIBase):
    def __init__(self, kmodel_path, model_input_size, labels, anchors, confidence_threshold=0.2, nms_threshold=0.5, rgb888p_size=[1920,1080], display_size=[800,480], debug_mode=0):
        super().__init__(kmodel_path, model_input_size, rgb888p_size, debug_mode)
        self.model_input_size = model_input_size; self.labels = labels; self.anchors = anchors; self.strides = [8,16,32]
        self.confidence_threshold = confidence_threshold; self.nms_threshold = nms_threshold
        self.rgb888p_size = [ALIGN_UP(rgb888p_size[0], 16), rgb888p_size[1]]; self.display_size = [ALIGN_UP(display_size[0], 16), display_size[1]]
        self.ui_colors = {'NORMAL': (255, 0, 255, 0), 'WARNING': (255, 255, 255, 0), 'ALARM': (255, 255, 0, 0)}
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
            pl.osd_img.draw_string_advanced(x1, y1-30, 24, f"ID:{obj_id} {state}", color=color)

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
# 主程序
# ==========================================
if __name__ == "__main__":
    display_mode = "lcd"
    display_size = [800,480]
    rgb888p_size = [1920,1080]

    FALL_MODEL = "/sdcard/examples/kmodel/yolov5n-falldown.kmodel"
    POSE_MODEL = "/sdcard/examples/kmodel/yolov8n-pose.kmodel"
    LABELS = ["Fall", "NoFall"]
    ANCHORS = [10,13,16,30,33,23,30,61,62,45,59,119,116,90,156,198,373,326]

    pl = PipeLine(rgb888p_size, display_size, display_mode)
    pl.create()

    fall_det = FallDetectionApp(FALL_MODEL, [640,640], LABELS, ANCHORS, 0.35, 0.45, rgb888p_size, display_size)
    fall_det.config_preprocess()

    pose_det = PersonKeyPointApp(POSE_MODEL, [320,320], 0.2, 0.5, rgb888p_size, display_size)
    pose_det.config_preprocess()

    tracker = SimpleTracker(max_disappeared=8, max_distance=150)
    clock = time.clock()

    print("==== 跌倒检测系统启动 (极致灵敏+物理兜底自锁版) ====")
    print("等待检测... 任何被识别为Fall的动作都将瞬间触发永久警报。")

    alarm_triggered_status = {}
    system_alarm_locked = False

    try:
        while True:
            clock.tick()
            img = pl.get_frame()
            pl.osd_img.clear()

            # --- 轮询按键复位 ---
            if reset_btn.value() == 0:
                print("\n🔄 [系统提示] 按键复位，解除警报！")
                system_alarm_locked = False
                stop_alarm()
                alarm_triggered_status.clear()
                for k in tracker.objects:
                    tracker.objects[k]['state'] = 'NORMAL'
                    tracker.objects[k]['fall_frames'] = 0

            # --- AI 推理 ---
            fall_res = fall_det.run(img)
            pose_res = pose_det.run(img)
            tracked = tracker.update(fall_res, LABELS)

            # --- OSD 绘制 ---
            pose_det.draw_result(pl, pose_res)
            fall_det.draw_tracked_objects(pl, tracked)

            # --- 判断报警 ---
            for obj_id, data in tracked.items():
                if data["state"] == "ALARM":
                    system_alarm_locked = True
                    if not alarm_triggered_status.get(obj_id, False):
                        reason_msg = "模型识别触发" if data['reason'] == "AI_Model_Detect" else "躺平强制接管"
                        print(f"🚨🚨🚨 [警报锁定] ID:{obj_id} 发生跌倒！触发原因: {reason_msg}")
                        alarm_triggered_status[obj_id] = True
                        save_event_evidence(img, obj_id, data['reason'])

            # --- 渲染报警 ---
            if system_alarm_locked:
                trigger_alarm_step()
                pl.osd_img.draw_rectangle(0, 0, display_size[0], display_size[1], color=(255,255,0,0), thickness=25)
                pl.osd_img.draw_string_advanced(100, 100, 80, "!!! FALL ALERT !!!", color=(255,255,0,0))
            else:
                stop_alarm()

            pl.show_image()
            gc.collect()

    except KeyboardInterrupt:
        print("用户终止程序")
    finally:
        stop_alarm()
        pl.destroy()
