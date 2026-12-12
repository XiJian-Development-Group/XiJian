import Foundation
import Network

/// 只监听 127.0.0.1 的最小 HTTP 服务。
final class HTTPServer {
    typealias Handler = (HTTPRequest) -> HTTPResponse

    private let handler: Handler
    private let queue = DispatchQueue(label: "com.skyc8266.xijian.agent.http")
    private var listener: NWListener?
    private(set) var port: UInt16 = 0

    init(handler: @escaping Handler) {
        self.handler = handler
    }

    /// 在 `preferredPort` 上尝试监听，被占用时向后找最多 8 个端口。
    @discardableResult
    func start(preferredPort: UInt16) throws -> UInt16 {
        var lastError: Error?
        for offset in 0..<8 {
            let candidate = preferredPort &+ UInt16(offset)
            guard let nwPort = NWEndpoint.Port(rawValue: candidate) else { continue }
            do {
                let port = try listen(on: nwPort)
                self.port = port
                return port
            } catch {
                lastError = error
            }
        }
        throw lastError ?? AgentError.portUnavailable
    }

    private func listen(on nwPort: NWEndpoint.Port) throws -> UInt16 {
        let parameters = NWParameters.tcp
        parameters.allowLocalEndpointReuse = true
        parameters.requiredLocalEndpoint = .hostPort(host: .ipv4(.loopback), port: nwPort)

        // 用 requiredLocalEndpoint 指定 127.0.0.1 与端口；此时不能再传 on:，
        // 否则 Network 框架会报 Invalid argument。
        // 只绑 127.0.0.1：用 requiredLocalEndpoint 指定地址与端口，
        // 不能再传 on:，否则 Network 会按通配地址监听（局域网也能连上）。
        let listener = try NWListener(using: parameters)
        let ready = DispatchSemaphore(value: 0)
        var startError: Error?
        var boundPort: UInt16 = nwPort.rawValue

        listener.stateUpdateHandler = { state in
            switch state {
            case .ready:
                if let port = listener.port?.rawValue { boundPort = port }
                ready.signal()
            case .failed(let error):
                startError = error
                ready.signal()
            default:
                break
            }
        }
        listener.newConnectionHandler = { [weak self] connection in
            self?.accept(connection)
        }
        listener.start(queue: queue)

        if ready.wait(timeout: .now() + 3) == .timedOut {
            listener.cancel()
            throw AgentError.listenerTimeout
        }
        if let startError {
            listener.cancel()
            throw startError
        }
        self.listener = listener
        return boundPort
    }

    func stop() {
        listener?.cancel()
        listener = nil
    }

    private func accept(_ connection: NWConnection) {
        connection.start(queue: queue)
        receive(on: connection, buffer: Data())
    }

    private func receive(on connection: NWConnection, buffer: Data) {
        connection.receive(minimumIncompleteLength: 1, maximumLength: 256 * 1024) { [weak self] data, _, isComplete, error in
            guard let self else { return }
            var accumulated = buffer
            if let data { accumulated.append(data) }

            if error != nil {
                connection.cancel()
                return
            }

            switch HTTPParser.parse(accumulated) {
            case .complete(let request, _):
                let response = self.handler(request)
                connection.send(content: response.serialized, completion: .contentProcessed { _ in
                    connection.cancel()
                })
            case .malformed:
                let response = HTTPResponse.text("bad request", status: 400)
                connection.send(content: response.serialized, completion: .contentProcessed { _ in
                    connection.cancel()
                })
            case .needMore:
                if isComplete {
                    connection.cancel()
                } else {
                    self.receive(on: connection, buffer: accumulated)
                }
            }
        }
    }
}

enum AgentError: LocalizedError {
    case portUnavailable
    case listenerTimeout
    case tokenMissing(String)
    case permissionDenied(String)
    case badRequest(String)

    var errorDescription: String? {
        switch self {
        case .portUnavailable:
            return "找不到可用端口"
        case .listenerTimeout:
            return "HTTP 监听启动超时"
        case .tokenMissing(let path):
            return "找不到 Core 的 token 文件：\(path)"
        case .permissionDenied(let name):
            return "缺少权限：\(name)"
        case .badRequest(let detail):
            return "请求不合法：\(detail)"
        }
    }
}
