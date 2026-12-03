<?php

declare(strict_types=1);

namespace FinSent;

final class Router
{
    /** @var list<array{0:string,1:string,2:callable,3:bool,4:?callable}> */
    private array $routes = [];

    public function get(string $pattern, callable $handler): void
    {
        $this->routes[] = ['GET', $pattern, $handler, false, null];
    }

    public function post(string $pattern, callable $handler): void
    {
        $this->routes[] = ['POST', $pattern, $handler, false, null];
    }

    /**
     * A GET whose answer is the same whoever asks and changes only when the data does: prices,
     * disclosures, studies, custody, funds. On a copy that keeps answers (FinSent\Cache) these are
     * the ones kept. Not for anything personal (portfolios, strategies, alarms, drawings, usage),
     * anything read from an outside service at the time of asking (quotes, intraday bars), or
     * anything the copy itself writes between two pushes (the social pulse). `$when` says, for
     * this one request, whether its answer is of that kind (a free-text search is not: there is no
     * end to the answers it would keep).
     *
     * While such an answer is computed, asking who the visitor is fails (Auth::sealed): an answer
     * that depended on it would be handed to everybody.
     * @param (callable():bool)|null $when
     */
    public function shared(string $pattern, callable $handler, ?callable $when = null): void
    {
        $this->routes[] = ['GET', $pattern, $handler, true, $when];
    }

    /**
     * The route of a request: its handler, the values of its {placeholders}, whether its answer is
     * shared, and the route's own test for this request.
     * @return array{0:callable,1:array<string,string>,2:bool,3:?callable}
     */
    public function find(string $method, string $path): array
    {
        $allowed = false;
        foreach ($this->routes as [$m, $pattern, $handler, $shared, $when]) {
            $regex = '#^' . preg_replace('#\{(\w+)\}#', '(?P<$1>[^/]+)', $pattern) . '$#';
            if (!preg_match($regex, $path, $matches)) {
                continue;
            }
            $allowed = true;
            if ($m !== $method) {
                continue;
            }
            return [$handler, array_filter($matches, 'is_string', ARRAY_FILTER_USE_KEY), $shared, $when];
        }
        throw new HttpError($allowed ? 405 : 404, $allowed ? 'method not allowed' : 'not found');
    }

    public function dispatch(string $method, string $path): void
    {
        [$handler, $args, $shared, $when] = $this->find($method, $path);
        $call = fn() => $handler(...array_map('urldecode', $args));
        if ($shared && ($when === null || $when())) {
            Cache::answer($path, fn() => Auth::sealed($call));
            return;
        }
        Http::json($call());
    }

    /** @return list<array{method:string,pattern:string,handler:callable,shared:bool}> every route, for tests */
    public function routes(): array
    {
        return array_map(fn(array $r) => ['method' => $r[0], 'pattern' => $r[1], 'handler' => $r[2], 'shared' => $r[3]], $this->routes);
    }
}
