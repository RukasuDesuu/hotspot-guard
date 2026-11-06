"""Check real twin_client.cpp with only Arduino/HTTP/RTOS boundaries replaced."""

import os
import shlex
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

root = Path(__file__).resolve().parents[2]
workspace = TemporaryDirectory(prefix="hotspot-client-check-")
work = Path(workspace.name)
(work / "freertos").mkdir(exist_ok=True)
for name in (
    "Arduino.h",
    "HTTPClient.h",
    "WiFi.h",
    "freertos/FreeRTOS.h",
    "freertos/task.h",
):
    (work / name).write_text("#pragma once\n")
(work / "main.cpp").write_text(
    r"""
#include <algorithm>
#include <cassert>
#include <cstdarg>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <string>
using StackType_t=uint8_t;
using BaseType_t=int;
using UBaseType_t=unsigned;
using TaskHandle_t=void*;
using portMUX_TYPE=int;
struct StaticTask_t {};
#define portMUX_INITIALIZER_UNLOCKED 0
#define portENTER_CRITICAL(lock) ((void)0)
#define portEXIT_CRITICAL(lock) ((void)0)
#define pdMS_TO_TICKS(ms) (ms)
#define pdTRUE 1
#define portMAX_DELAY 0xffffffffu
void vTaskDelay(uint32_t) {}
void xTaskNotifyGive(TaskHandle_t) {}
uint32_t ulTaskNotifyTake(int,uint32_t) { return 0; }
TaskHandle_t xTaskCreateStaticPinnedToCore(void(*)(void*),const char*,uint32_t,void*,unsigned,StackType_t*,StaticTask_t*,int) { return nullptr; }
uint32_t millis() { return 0; }
constexpr int WL_CONNECTED=3,WIFI_STA=1,HTTPC_ERROR_NOT_CONNECTED=-1,HTTPC_ERROR_CONNECTION_REFUSED=-2;
struct FakeWiFi {int status(){return WL_CONNECTED;} void mode(int){} void setAutoReconnect(bool){} void begin(const char*,const char*){}} WiFi;
std::string body,logs;
unsigned reads=0;
struct WiFiClient {size_t readBytes(char* dst,size_t n){++reads;n=std::min(n,body.size());std::memcpy(dst,body.data(),n);return n;}};
struct HTTPClient {
 int status=422; WiFiClient stream;
 bool begin(WiFiClient&,const char*){return true;}
 void addHeader(const char*,const char*){}
 int POST(uint8_t*,size_t){return status;}
 int getSize(){return static_cast<int>(body.size());}
 WiFiClient* getStreamPtr(){return &stream;}
 void end(){} void setReuse(bool){} void setConnectTimeout(uint32_t){} void setTimeout(uint32_t){}
};
struct FakeSerial {void printf(const char* format,...){char line[2048];va_list args;va_start(args,format);std::vsnprintf(line,sizeof(line),format,args);va_end(args);logs+=line;}} Serial;
#include "@CLIENT_SOURCE@"
int main(){
 HTTPClient http;WiFiClient tcp;
 TwinSample sample={0,0.3,298.15,320,330,0.3,true};
 body=R"({"detail":[{"type":"extra_forbidden","loc":["body","I_load_before"],"msg":"Extra inputs are not permitted","input":0.3}]})";
 assert(SendWithRetry(http,tcp,sample)==TwinOutcome::kRejected);
 assert(logs.find("extra_forbidden")!=std::string::npos);
 assert(logs.find("0.7.0")!=std::string::npos);
  assert(SendWithRetry(http,tcp,sample)==TwinOutcome::kRejected);
 assert(reads==1);
 assert(logs.find("extra_forbidden",logs.find("extra_forbidden")+1)==std::string::npos);
 assert(g_stats.rejected==2 && g_stats.retries==0);
 body.assign(10000,'x');
 g_logged_first_422=false; // Simula outro boot com um corpo maior que o buffer.
 logs.clear();
 assert(SendWithRetry(http,tcp,sample)==TwinOutcome::kRejected);
 assert(reads==2 && logs.size()<700);
 assert(logs.find(std::string(512,'x'))==std::string::npos);
 http.status=200;
 body=R"({"theta_oil_pred":40,"theta_hs_pred":50,"residual_oil":0,"residual_hs":0,"cusum_pos":0,"cusum_neg":0,"life_consumed_h":0,"alarm":"none","fault_hypothesis":null})";
 assert(SendWithRetry(http,tcp,sample)==TwinOutcome::kDelivered);
 assert(g_stats.sent_ok==1 && g_has_reply);
 puts("PASS: first 422 diagnostic once; body bounded to 511 bytes; rejection/retry and 2xx paths preserved");
}
""".replace("@CLIENT_SOURCE@", str(root / "firmware/src/twin_client.cpp"))
)
cmd = shlex.split(os.environ.get("CXX", "c++")) + [
    "-std=c++17",
    "-ffunction-sections",
    "-fdata-sections",
    f"-I{work}",
    f"-I{root / 'firmware/src'}",
    f"-I{root / 'firmware/.pio/libdeps/native/ArduinoJson/src'}",
    str(work / "main.cpp"),
    str(root / "firmware/src/twin_wire.cpp"),
    str(root / "firmware/src/twin_drain.cpp"),
    str(root / "firmware/src/sample_ring.cpp"),
    "-Wl,--gc-sections",
    "-o",
    str(work / "check"),
]
subprocess.run(cmd, check=True)
subprocess.run([work / "check"], check=True)
