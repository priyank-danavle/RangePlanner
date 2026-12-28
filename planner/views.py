import json
from urllib.parse import urlencode

from django.core.exceptions import RequestDataTooBig
from django.http import JsonResponse
from django.urls import reverse
from django.views.decorators.http import require_GET

from . import locations
from .errors import PlanError
from .service import plan


def route(request):
    try:
        if request.method == "GET":
            args = request.GET
        elif request.method == "POST":
            if request.content_type != "application/json":
                raise PlanError("unsupported_media", "Send a JSON object.", 415)
            try:
                args = json.loads(request.body)
            except (ValueError, RecursionError) as exc:
                raise PlanError("invalid_json", "Send valid JSON.") from exc
            except RequestDataTooBig as exc:
                raise PlanError("too_large", "Request exceeds 8 KB.", 413) from exc
            if not isinstance(args, dict):
                raise PlanError("invalid_input", "Provide an object with start and finish.")
        else:
            response = JsonResponse(
                {
                    "error": {
                        "code": "method_not_allowed",
                        "message": "Use GET or POST.",
                    }
                },
                status=405,
            )
            response["Allow"] = "GET, POST"
            return response
        start = locations.resolve(args.get("start"), "start")
        finish = locations.resolve(args.get("finish"), "finish")
        result, cached = plan(start, finish)
        if cached:
            result = {**result, "routing_calls": 0}
        query = urlencode({k: args[k].strip() for k in ("start", "finish")})
        url = request.build_absolute_uri(reverse("map") + "?" + query)
        response = JsonResponse(
            {
                "start": start.label,
                "finish": finish.label,
                "map_url": url,
                "cached": cached,
                **result,
            },
            json_dumps_params={"separators": (",", ":")},
        )
        response["Cache-Control"] = "private, no-store"
        return response
    except PlanError as exc:
        return JsonResponse(
            {"error": {"code": exc.code, "message": str(exc)}}, status=exc.status
        )


@require_GET
def places(request):
    return JsonResponse({"results": locations.suggestions(request.GET.get("q", "")[:100])})
