/*
 * Smart Blind Glasses (evo11) - Single ESP32-CAM Firmware
 *
 * Board: AI-Thinker ESP32-CAM (OV2640)
 * Arduino IDE Settings:
 *   - Board: "AI Thinker ESP32-CAM"
 *   - Partition Scheme: "Huge APP (3MB No OTA/1MB SPIFFS)"
 *
 * Features:
 *  - Creates Wi-Fi Access Point: "BlindGlasses_AP" (IP: 192.168.4.1)
 *  - Optional STA mode: set STA_SSID / STA_PASS below to also join your phone hotspot / Wi-Fi
 *  - Low-latency MJPEG video stream: http://192.168.4.1:81/stream
 *  - Single JPEG snapshot:           http://192.168.4.1/capture
 *  - JSON health status:             http://192.168.4.1/status
 *  - Flash LED toggle:               http://192.168.4.1/flash?on=1
 *  - Non-blocking left/right haptic motors (GPIO 13 / GPIO 14):
 *      http://192.168.4.1/vibrate?side=left&ms=300
 *      http://192.168.4.1/vibrate?side=right&ms=300
 *      http://192.168.4.1/vibrate?side=both&ms=400
 */

#include "esp_camera.h"
#include "esp_http_server.h"
#include <WiFi.h>

// ---------------- Wi-Fi Configuration ----------------
const char *AP_SSID = "BlindGlasses_AP";
const char *AP_PASS = "blind1234"; // Minimum 8 characters

// Optional: Fill in your phone hotspot or router Wi-Fi so the glasses & phone share internet
const char *STA_SSID = "";
const char *STA_PASS = "";

// ---------------- Motor & Flash Pins ----------------
// GPIO 13 & 14 are free SD-card pins (avoids GPIO 12 boot-strapping issue)
#define MOTOR_LEFT_PIN  13
#define MOTOR_RIGHT_PIN 14
#define FLASH_LED_PIN    4

// ---------------- AI-Thinker ESP32-CAM Pinout ----------------
#define PWDN_GPIO_NUM     32
#define RESET_GPIO_NUM    -1
#define XCLK_GPIO_NUM      0
#define SIOD_GPIO_NUM     26
#define SIOC_GPIO_NUM     27

#define Y9_GPIO_NUM       35
#define Y8_GPIO_NUM       34
#define Y7_GPIO_NUM       39
#define Y6_GPIO_NUM       36
#define Y5_GPIO_NUM       21
#define Y4_GPIO_NUM       19
#define Y3_GPIO_NUM       18
#define Y2_GPIO_NUM        5
#define VSYNC_GPIO_NUM    25
#define HREF_GPIO_NUM     23
#define PCLK_GPIO_NUM     22

// ---------------- Non-Blocking Motor & Flash State ----------------
unsigned long leftOffTime  = 0;
unsigned long rightOffTime = 0;
bool flashOn = false;

void triggerMotor(const String &side, unsigned long durationMs) {
  if (durationMs > 2000) durationMs = 2000; // Safety cap: 2 seconds max
  unsigned long now = millis();

  if (side == "left" || side == "both") {
    digitalWrite(MOTOR_LEFT_PIN, HIGH);
    leftOffTime = now + durationMs;
  }
  if (side == "right" || side == "both") {
    digitalWrite(MOTOR_RIGHT_PIN, HIGH);
    rightOffTime = now + durationMs;
  }
}

void updateMotors() {
  unsigned long now = millis();
  if (leftOffTime > 0 && (long)(now - leftOffTime) >= 0) {
    digitalWrite(MOTOR_LEFT_PIN, LOW);
    leftOffTime = 0;
  }
  if (rightOffTime > 0 && (long)(now - rightOffTime) >= 0) {
    digitalWrite(MOTOR_RIGHT_PIN, LOW);
    rightOffTime = 0;
  }
}

// ---------------- HTTP Helpers & Handlers ----------------
#define PART_BOUNDARY "123456789000000000000987654321"
static const char *_STREAM_CONTENT_TYPE = "multipart/x-mixed-replace;boundary=" PART_BOUNDARY;
static const char *_STREAM_BOUNDARY = "\r\n--" PART_BOUNDARY "\r\n";
static const char *_STREAM_PART = "Content-Type: image/jpeg\r\nContent-Length: %u\r\n\r\n";

httpd_handle_t stream_httpd = NULL;
httpd_handle_t cmd_httpd    = NULL;

static void setCorsHeaders(httpd_req_t *req) {
  httpd_resp_set_hdr(req, "Access-Control-Allow-Origin", "*");
  httpd_resp_set_hdr(req, "Cache-Control", "no-store");
}

static esp_err_t stream_handler(httpd_req_t *req) {
  camera_fb_t *fb = NULL;
  esp_err_t res = ESP_OK;
  char part_buf[64];

  setCorsHeaders(req);
  res = httpd_resp_set_type(req, _STREAM_CONTENT_TYPE);
  if (res != ESP_OK) return res;

  while (true) {
    updateMotors();

    fb = esp_camera_fb_get();
    if (!fb) {
      Serial.println("[CAM] Capture failed");
      res = ESP_FAIL;
      break;
    }

    size_t hlen = snprintf(part_buf, sizeof(part_buf), _STREAM_PART, fb->len);
    res = httpd_resp_send_chunk(req, _STREAM_BOUNDARY, strlen(_STREAM_BOUNDARY));
    if (res == ESP_OK) res = httpd_resp_send_chunk(req, part_buf, hlen);
    if (res == ESP_OK) res = httpd_resp_send_chunk(req, (const char *)fb->buf, fb->len);

    esp_camera_fb_return(fb);
    fb = NULL;

    if (res != ESP_OK) break;
    delay(25); // ~30-40 fps cap to keep Wi-Fi & motors responsive
  }
  return res;
}

static esp_err_t capture_handler(httpd_req_t *req) {
  setCorsHeaders(req);
  camera_fb_t *fb = esp_camera_fb_get();
  if (!fb) {
    httpd_resp_send_500(req);
    return ESP_FAIL;
  }
  httpd_resp_set_type(req, "image/jpeg");
  httpd_resp_set_hdr(req, "Content-Disposition", "inline; filename=capture.jpg");
  esp_err_t res = httpd_resp_send(req, (const char *)fb->buf, fb->len);
  esp_camera_fb_return(fb);
  return res;
}

static esp_err_t vibrate_handler(httpd_req_t *req) {
  setCorsHeaders(req);
  char query[128] = {0};
  String side = "both";
  unsigned long ms = 300;

  if (httpd_req_get_url_query_str(req, query, sizeof(query)) == ESP_OK) {
    char param[32];
    if (httpd_query_key_value(query, "side", param, sizeof(param)) == ESP_OK) {
      side = String(param);
      side.toLowerCase();
    }
    if (httpd_query_key_value(query, "ms", param, sizeof(param)) == ESP_OK) {
      long parsed = atol(param);
      if (parsed > 0) ms = (unsigned long)parsed;
    }
  }

  triggerMotor(side, ms);

  String resp = "{\"status\":\"ok\",\"side\":\"" + side + "\",\"ms\":" + String(ms) + "}";
  httpd_resp_set_type(req, "application/json");
  httpd_resp_send(req, resp.c_str(), resp.length());
  return ESP_OK;
}

static esp_err_t flash_handler(httpd_req_t *req) {
  setCorsHeaders(req);
  char query[64] = {0};
  if (httpd_req_get_url_query_str(req, query, sizeof(query)) == ESP_OK) {
    char param[16];
    if (httpd_query_key_value(query, "on", param, sizeof(param)) == ESP_OK) {
      flashOn = (atoi(param) != 0);
    }
  } else {
    flashOn = !flashOn;
  }

  digitalWrite(FLASH_LED_PIN, flashOn ? HIGH : LOW);
  String resp = String("{\"status\":\"ok\",\"flash\":") + (flashOn ? "true" : "false") + "}";
  httpd_resp_set_type(req, "application/json");
  httpd_resp_send(req, resp.c_str(), resp.length());
  return ESP_OK;
}

static esp_err_t status_handler(httpd_req_t *req) {
  setCorsHeaders(req);
  String staIp = (WiFi.status() == WL_CONNECTED) ? WiFi.localIP().toString() : "";
  String resp = "{\"status\":\"online\",\"ap_ip\":\"" + WiFi.softAPIP().toString() +
                "\",\"sta_ip\":\"" + staIp +
                "\",\"flash\":" + String(flashOn ? "true" : "false") +
                ",\"psram\":" + String(psramFound() ? "true" : "false") +
                ",\"rssi\":" + String(WiFi.RSSI()) + "}";
  httpd_resp_set_type(req, "application/json");
  httpd_resp_send(req, resp.c_str(), resp.length());
  return ESP_OK;
}

static esp_err_t index_handler(httpd_req_t *req) {
  setCorsHeaders(req);
  const char *html =
    "<!DOCTYPE html><html><head><meta name='viewport' content='width=device-width,initial-scale=1'>"
    "<title>evo11 ESP32-CAM</title></head><body style='font-family:sans-serif;background:#090d16;color:#f1f5f9;padding:20px'>"
    "<h2>evo11 BlindGlasses ESP32-CAM</h2>"
    "<p><a style='color:#22d3ee' href='http://192.168.4.1:81/stream'>Live Stream (:81/stream)</a> | "
    "<a style='color:#22d3ee' href='/capture'>Snapshot</a> | "
    "<a style='color:#22d3ee' href='/status'>Status JSON</a></p>"
    "<p>Motors: "
    "<a style='color:#10b981' href='/vibrate?side=left&ms=300'>Buzz Left</a> | "
    "<a style='color:#10b981' href='/vibrate?side=both&ms=300'>Buzz Both</a> | "
    "<a style='color:#10b981' href='/vibrate?side=right&ms=300'>Buzz Right</a></p>"
    "<p>Flash LED: <a style='color:#f59e0b' href='/flash?on=1'>ON</a> | "
    "<a style='color:#f59e0b' href='/flash?on=0'>OFF</a></p>"
    "</body></html>";
  httpd_resp_set_type(req, "text/html");
  httpd_resp_send(req, html, strlen(html));
  return ESP_OK;
}

void startServers() {
  httpd_config_t config = HTTPD_DEFAULT_CONFIG();
  config.server_port = 80;
  config.max_uri_handlers = 8;

  httpd_uri_t index_uri   = { .uri = "/",        .method = HTTP_GET, .handler = index_handler,   .user_ctx = NULL };
  httpd_uri_t capture_uri = { .uri = "/capture", .method = HTTP_GET, .handler = capture_handler, .user_ctx = NULL };
  httpd_uri_t vibrate_uri = { .uri = "/vibrate", .method = HTTP_GET, .handler = vibrate_handler, .user_ctx = NULL };
  httpd_uri_t flash_uri   = { .uri = "/flash",   .method = HTTP_GET, .handler = flash_handler,   .user_ctx = NULL };
  httpd_uri_t status_uri  = { .uri = "/status",  .method = HTTP_GET, .handler = status_handler,  .user_ctx = NULL };

  if (httpd_start(&cmd_httpd, &config) == ESP_OK) {
    httpd_register_uri_handler(cmd_httpd, &index_uri);
    httpd_register_uri_handler(cmd_httpd, &capture_uri);
    httpd_register_uri_handler(cmd_httpd, &vibrate_uri);
    httpd_register_uri_handler(cmd_httpd, &flash_uri);
    httpd_register_uri_handler(cmd_httpd, &status_uri);
  }

  // Separate port 81 keeps MJPEG streaming from blocking /vibrate and /flash
  httpd_config_t stream_config = HTTPD_DEFAULT_CONFIG();
  stream_config.server_port = 81;
  stream_config.ctrl_port = 32769;
  httpd_uri_t stream_uri = { .uri = "/stream", .method = HTTP_GET, .handler = stream_handler, .user_ctx = NULL };

  if (httpd_start(&stream_httpd, &stream_config) == ESP_OK) {
    httpd_register_uri_handler(stream_httpd, &stream_uri);
  }
}

void setup() {
  Serial.begin(115200);
  Serial.setDebugOutput(false);

  pinMode(MOTOR_LEFT_PIN, OUTPUT);
  pinMode(MOTOR_RIGHT_PIN, OUTPUT);
  digitalWrite(MOTOR_LEFT_PIN, LOW);
  digitalWrite(MOTOR_RIGHT_PIN, LOW);

  pinMode(FLASH_LED_PIN, OUTPUT);
  digitalWrite(FLASH_LED_PIN, LOW);

  camera_config_t config;
  config.ledc_channel = LEDC_CHANNEL_0;
  config.ledc_timer   = LEDC_TIMER_0;
  config.pin_d0       = Y2_GPIO_NUM;
  config.pin_d1       = Y3_GPIO_NUM;
  config.pin_d2       = Y4_GPIO_NUM;
  config.pin_d3       = Y5_GPIO_NUM;
  config.pin_d4       = Y6_GPIO_NUM;
  config.pin_d5       = Y7_GPIO_NUM;
  config.pin_d6       = Y8_GPIO_NUM;
  config.pin_d7       = Y9_GPIO_NUM;
  config.pin_xclk     = XCLK_GPIO_NUM;
  config.pin_pclk     = PCLK_GPIO_NUM;
  config.pin_vsync    = VSYNC_GPIO_NUM;
  config.pin_href     = HREF_GPIO_NUM;
  config.pin_sccb_sda = SIOD_GPIO_NUM;
  config.pin_sccb_scl = SIOC_GPIO_NUM;
  config.pin_pwdn     = PWDN_GPIO_NUM;
  config.pin_reset    = RESET_GPIO_NUM;
  config.xclk_freq_hz = 20000000;
  config.pixel_format = PIXFORMAT_JPEG;

  if (psramFound()) {
    config.frame_size   = FRAMESIZE_VGA;       // 640x480 for crisp object & face detection
    config.jpeg_quality = 12;
    config.fb_count     = 2;
    config.grab_mode    = CAMERA_GRAB_LATEST;  // Always return newest frame (lowest latency)
  } else {
    config.frame_size   = FRAMESIZE_CIF;
    config.jpeg_quality = 15;
    config.fb_count     = 1;
  }

  esp_err_t err = esp_camera_init(&config);
  if (err != ESP_OK) {
    Serial.printf("Camera init failed with error 0x%x\n", err);
    // Blink flash LED briefly to signal camera hardware error
    for (int i = 0; i < 4; i++) {
      digitalWrite(FLASH_LED_PIN, HIGH);
      delay(120);
      digitalWrite(FLASH_LED_PIN, LOW);
      delay(120);
    }
    return;
  }

  sensor_t *s = esp_camera_sensor_get();
  if (s) {
    s->set_brightness(s, 0);
    s->set_contrast(s, 1);
    s->set_saturation(s, 0);
    s->set_whitebal(s, 1);
    s->set_awb_gain(s, 1);
    s->set_exposure_ctrl(s, 1);
    s->set_aec2(s, 1);
    s->set_gain_ctrl(s, 1);
  }

  WiFi.mode(WIFI_AP_STA);
  WiFi.setSleep(false); // Disable modem sleep for fast stream & motor response
  WiFi.softAP(AP_SSID, AP_PASS);
  Serial.print("[AP] BlindGlasses_AP IP: ");
  Serial.println(WiFi.softAPIP());

  if (strlen(STA_SSID) > 0) {
    WiFi.begin(STA_SSID, STA_PASS);
    Serial.printf("[STA] Connecting to %s", STA_SSID);
    unsigned long startWait = millis();
    while (WiFi.status() != WL_CONNECTED && (millis() - startWait) < 8000) {
      delay(250);
      Serial.print(".");
    }
    Serial.println();
    if (WiFi.status() == WL_CONNECTED) {
      Serial.print("[STA] Connected! LAN IP: ");
      Serial.println(WiFi.localIP());
    } else {
      Serial.println("[STA] Timed out; AP mode remains active.");
    }
  }

  Serial.println("Stream URL:  http://192.168.4.1:81/stream");
  Serial.println("Vibrate URL: http://192.168.4.1/vibrate?side=left&ms=300");

  startServers();
}

void loop() {
  updateMotors();
  delay(10);
}
