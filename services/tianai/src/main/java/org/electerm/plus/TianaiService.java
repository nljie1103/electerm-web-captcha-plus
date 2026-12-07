package org.electerm.plus;

import cloud.tianai.captcha.application.ImageCaptchaApplication;
import cloud.tianai.captcha.application.TACBuilder;
import cloud.tianai.captcha.application.vo.ImageCaptchaVO;
import cloud.tianai.captcha.common.response.ApiResponse;
import cloud.tianai.captcha.resource.common.model.dto.Resource;
import cloud.tianai.captcha.validator.common.model.dto.ImageCaptchaTrack;
import com.google.gson.Gson;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.HashMap;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;

public final class TianaiService {
    private static final Gson JSON = new Gson();
    private static final Set<String> TYPES = Set.of("SLIDER", "ROTATE", "CONCAT", "WORD_IMAGE_CLICK", "POW");
    private static final int LIMIT = 64 * 1024;
    private static final long TTL = 120_000;
    private final Map<String, Long> issued = new HashMap<>();
    private final ImageCaptchaApplication captcha;
    private final byte[] auth;

    private TianaiService(String token) {
        auth = ("Bearer " + token).getBytes(StandardCharsets.UTF_8);
        var builder = TACBuilder.builder().addDefaultTemplate().expire("default", TTL)
            .expire("WORD_IMAGE_CLICK", TTL).expire("POW", TTL);
        for (String type : Set.of("SLIDER", "ROTATE", "CONCAT", "WORD_IMAGE_CLICK")) {
            builder.addResource(type, new Resource("classpath", "META-INF/cut-image/resource/1.jpg"));
            for (int i = 1; i <= 16; i++) {
                String resource = "plus-backgrounds/background-%02d.jpg".formatted(i);
                if (TianaiService.class.getClassLoader().getResource(resource) == null) {
                    throw new IllegalStateException("Missing built-in Tianai background: " + resource);
                }
                builder.addResource(type, new Resource("classpath", resource));
            }
        }
        captcha = builder.build();
    }

    private static void reply(HttpExchange exchange, int status, Object body) throws IOException {
        byte[] bytes = JSON.toJson(body).getBytes(StandardCharsets.UTF_8);
        exchange.getResponseHeaders().set("Content-Type", "application/json; charset=utf-8");
        exchange.getResponseHeaders().set("Cache-Control", "no-store");
        exchange.sendResponseHeaders(status, bytes.length);
        exchange.getResponseBody().write(bytes);
    }

    private void handle(HttpExchange exchange) throws IOException {
        try (exchange) {
            String header = exchange.getRequestHeaders().getFirst("Authorization");
            if (header == null || !MessageDigest.isEqual(auth, header.getBytes(StandardCharsets.UTF_8))) {
                reply(exchange, 401, Map.of("ok", false)); return;
            }
            if (!"POST".equals(exchange.getRequestMethod())) {
                reply(exchange, 405, Map.of("ok", false)); return;
            }
            String path = exchange.getRequestURI().getPath();
            if (!Set.of("/generate", "/verify", "/health").contains(path)) {
                reply(exchange, 404, Map.of("ok", false)); return;
            }
            if (path.equals("/health")) { reply(exchange, 200, Map.of("ok", true)); return; }
            try {
                byte[] bytes = exchange.getRequestBody().readNBytes(LIMIT + 1);
                if (bytes.length > LIMIT) {
                    reply(exchange, 413, Map.of("ok", false)); return;
                }
                JsonObject body = JsonParser.parseString(new String(bytes, StandardCharsets.UTF_8)).getAsJsonObject();
                synchronized (issued) {
                    long now = System.currentTimeMillis();
                    issued.values().removeIf(expiry -> expiry <= now);
                    if (path.equals("/generate")) {
                        String type = body.get("type").getAsString();
                        if (body.size() != 1 || !TYPES.contains(type)) {
                            reply(exchange, 400, Map.of("ok", false)); return;
                        }
                        if (issued.size() >= 1024) {
                            reply(exchange, 429, Map.of("ok", false)); return;
                        }
                        ApiResponse<ImageCaptchaVO> result = captcha.generateCaptcha(type);
                        if (!result.isSuccess() || result.getData() == null) {
                            reply(exchange, 503, Map.of("ok", false)); return;
                        }
                        ImageCaptchaVO data = result.getData();
                        issued.put(data.getId(), now + TTL);
                        reply(exchange, 200, result);
                    } else {
                        if (body.size() != 2 || !body.has("id") || !body.has("data")) {
                            reply(exchange, 400, Map.of("ok", false)); return;
                        }
                        String id = body.get("id").getAsString();
                        // Consume on every attempt, even failed validation.
                        if (issued.remove(id) == null) {
                            reply(exchange, 200, Map.of("ok", false)); return;
                        }
                        ImageCaptchaTrack track = JSON.fromJson(body.get("data"), ImageCaptchaTrack.class);
                        if (track == null || track.getTrackList() != null && track.getTrackList().size() > 2048) {
                            reply(exchange, 200, Map.of("ok", false)); return;
                        }
                        ApiResponse<?> result = captcha.matching(id, track);
                        reply(exchange, 200, Map.of("ok", result.isSuccess()));
                    }
                }
            } catch (RuntimeException e) {
                // No request, exception, token or answer in responses/logs.
                reply(exchange, 400, Map.of("ok", false));
            }
        }
    }

    public static void main(String[] args) throws Exception {
        String token = System.getenv("TIANAI_TOKEN");
        if (token == null || !token.matches("[A-Za-z0-9_-]{32,128}")) {
            throw new IllegalArgumentException("TIANAI_TOKEN must contain 32-128 URL-safe characters");
        }
        String host = System.getenv().getOrDefault("TIANAI_BIND", "127.0.0.1");
        int port = Integer.parseInt(System.getenv().getOrDefault("TIANAI_PORT", "8081"));
        var service = new TianaiService(token);
        var server = HttpServer.create(new InetSocketAddress(host, port), 32);
        var executor = new ThreadPoolExecutor(4, 4, 0L, TimeUnit.MILLISECONDS,
            new ArrayBlockingQueue<>(32), new ThreadPoolExecutor.AbortPolicy());
        server.setExecutor(executor);
        server.createContext("/", service::handle);
        Runtime.getRuntime().addShutdownHook(new Thread(() -> {
            server.stop(0);
            executor.shutdownNow();
            try { service.captcha.close(); } catch (Exception ignored) { }
        }));
        server.start();
        System.out.println("TIANAI_READY " + server.getAddress().getPort());
        System.out.flush();
        // Managed child exits even when its Node parent is killed abruptly.
        if ("1".equals(System.getenv("TIANAI_MANAGED"))) {
            Thread parent = new Thread(() -> {
                try { while (System.in.read() != -1) {} } catch (IOException ignored) {}
                System.exit(0);
            }, "parent-lifetime");
            parent.setDaemon(true);
            parent.start();
        }
    }
}
