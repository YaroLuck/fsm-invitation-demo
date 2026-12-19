from django.shortcuts import render


def client_view(request):
    """Минимальный веб-клиент: всё общение с бэкендом идёт через REST API."""
    return render(request, "client/index.html")
