/*
 * Smart Blind Glasses - Single ESP32-CAM Firmware
 *
 * Features:
 *  - Creates Wi-Fi Access Point: "BlindGlasses_AP" (IP: 192.168.4.1)
 *  - Serves live MJPEG video stream at http://192.168.4.1/stream
 *  - Serves single JPEG snapshot at http://192.168.4.1/capture
 *  - Triggers left/right coin vibration motors non-blockingly:
 *      http://192.168.4.1/vibrate?side=left&ms=300
 *      http://192.168.4.1/vibrate?side=right&ms=300
 *      http://192.168.4.1/vibrate?side=both&ms=400
 *
 * Board: AI-Thinker ESP32-CAM
 */

#include "esp_camera.h"
#include "esp_http_server.h"
#include <WiFi.h>

// ---------------- Wi-Fi AP Configuration ----------------
const char *AP_SSID = "BlindGlasses_AP";
const char *AP_PASS = "blind1234"; // Minimum 8 characters

// ---------------- Motor Pins (Free SD-Card GPIOs) ----------------
// Using GPIO 13 and GPIO 14 (avoiding GPIO 12 strapping pin issues)
#define MOTOR_LEFT_PIN  13
#define MOTOR_RIGHT_PIN 14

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

#define FLASH_LED_PIN      4

// ---------------- Non-Blocking Motor Timers ----------------
unsigned long leftOffTime  = 0;
unsigned long rightOffTime = 0;

void triggerMotor(const String &side, unsigned long durationMs) {
  if (durationMs > 2000) durationMs = 2000; // Safety cap: max 2 seconds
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

// ---------------- HTTP Handlers ----------------
#define PART_BOUNDARY "123456789000000000000987654321"
static const char *_STREAM_CONTENT_TYPE = "multipart/x-mixed-replace;boundary=" PART_BOUNDARY;
static const char *_STREAM_BOUNDARY = "\r\n--" PART_BOUNDARY "\r\n";
static const char *_STREAM_PART = "Content-Type: image/jpeg\r\nContent-Length: %u\r\n\r\n";

httpd_handle_t stream_httpd = NULL;
httpd_handle_t cmd_httpd    = NULL;

static esp_err_t stream_handler(httpd_req_t *req) {
  camera_fb_t *fb = NULL;
  esp_err_t res = ESP_OK;
  char part_buf[64];

  res = httpd_resp_set_type(req, _STREAM_CONTENT_TYPE);
  if (res != ESP_OK) return res;

  while (true) {
    updateMotors();

    fb = esp_camera_fb_get();
    if (!fb) {
      Serial.println("Camera capture failed");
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
    delay(30); // ~30 fps cap to keep Wi-Fi stable
  }
  return res;
}

static esp_err_t capture_handler(httpd_req_t *req) {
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

static esp_err_t index_handler(httpd_req_t *req) {
  const char *html =
    "<html><body><h2>BlindGlasses ESP32-CAM</h2>"
    "<p><a href='/stream'>Live Stream</a> | <a href='/capture'>Snapshot</a></p>"
    "<p>Test Motors: "
    "<a href='/vibrate?side=left&ms=300'>Left</a> | "
    "<a href='/vibrate?side=right&ms=300'>Right</a> | "
    "<a href='/vibrate?side=both&ms=300'>Both</a></p>"
    "</body></html>";
  httpd_resp_set_type(req, "text/html");
  httpd_resp_send(req, html, strlen(html));
  return ESP_OK;
}

void startServers() {
  httpd_config_t config = HTTPD_DEFAULT_CONFIG();
  config.server_port = 80;

  httpd_uri_t index_uri   = { .uri = "/",        .method = HTTP_GET, .handler = index_handler,   .user_ctx = NULL };
  httpd_uri_t capture_uri = { .uri = "/capture", .method = HTTP_GET, .handler = capture_handler, .user_ctx = NULL };
  httpd_uri_t vibrate_uri = { .uri = "/vibrate", .method = HTTP_GET, .handler = vibrate_handler, .user_ctx = NULL };

  if (httpd_start(&cmd_httpd, &config) == ESP_OK) {
    httpd_register_uri_handler(cmd_httpd, &index_uri);
    httpd_register_uri_handler(cmd_httpd, &capture_uri);
    httpd_register_uri_handler(cmd_httpd, &vibrate_uri);
  }

  // Run stream on port 81 or same server? Separate port 81 prevents /vibrate from blocking!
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

  // VGA (640x480) is fast and plenty clear for Gemini obstacle detection
  if (psramFound()) {
    config.frame_size = FRAMESIZE_VGA;
    config.jpeg_quality = 14;
    config.fb_count = 2;
  } else {
    config.frame_size = FRAMESIZE_CIF;
    config.jpeg_quality = 16;
    config.fb_count = 1;
  }

  esp_err_t err = esp_camera_init(&config);
  if (err != ESP_OK) {
    Serial.printf("Camera init failed with error 0x%x\n", err);
    return;
  }

  // Start Wi-Fi Access Point
  WiFi.softAP(AP_SSID, AP_PASS);
  IPAddress ip = WiFi.softAPIP();
  Serial.print("BlindGlasses AP started. IP: ");
  Serial.println(ip);
  Serial.println("Stream URL:  http://192.168.4.1:81/stream");
  Serial.println("Vibrate URL: http://192.168.4.1/vibrate?side=left&ms=300");

  startServers();
}

void loop() {
  updateMotors();
  delay(10);
}
